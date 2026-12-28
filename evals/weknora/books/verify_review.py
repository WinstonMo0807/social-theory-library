"""Check the private chapter review through researchDesk, including the existing Swift decoder.

Only anonymous counts and response digests persist. The records and exact quotes
stay in memory. No authenticated HTTP request or new account is needed.
"""
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from books.knowledge import reopen
from d2_desk_decode import decode
from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from d2_work import BASE, desk

VERSION = "review-check-1"


def expected(book, records, visible, version):
    """Derive separate uses from primary records, without calling the desk's selection code."""
    from catalog.services.academic_wiki import page_link
    groups = defaultdict(dict)
    uses = defaultdict(list)
    drafts, context = {}, {}
    def add(focus, pid, entries):
        units = [entry["unit"] for entry in entries]
        ids = tuple(u["id"] for u in units)
        uid = key([version,book.snapshot,focus,pid,ids])
        refs = {p[k]["id"]:p[k] for e in entries for p in e["selected"] for k in ("ref","parent")}
        for u in units:
            for mid in u["revisit"]:
                refs[mid] = context[mid]
        proof = Counter()
        for ref in refs.values():
            for s, text in zip(ref["segments"],book.verify(ref),strict=True):
                url = page_link(dict(ref,segments=[s]))
                proof[(ref["edition"],url,s["page_number"],s["start"],s["end"],text)] += 1
        valid(uid not in groups[focus], "duplicate_card")
        groups[focus][uid] = (pid,units,proof)

    for record in records:
        context.update((p["id"],p) for p in record["context"])
        entries = [e for e in record["entries"] if e["unit"]["id"] in visible]
        for e in entries:
            unit = e["unit"]
            drafts[unit["id"]] = e
            for binding in unit["evidence"]:
                if binding["role"]!="context":
                    uses[binding["ref"]["id"]].append((unit["id"],binding["role"]))
        for focus, subset in (("all",entries),("scope",[e for e in entries if not e["unit"]["scope"].strip()]),
                              ("revisit",[e for e in entries if e["unit"]["revisit"]])):
            if subset:
                add(focus,None,subset)
    for pid, rows in uses.items():
        if len(rows)>1:
            entries = [drafts[uid] for uid,_ in rows]
            add("shared",pid,entries)
            if len({r for _,r in rows})>1:
                add("roles",pid,entries)
    return groups


def verify(check,store):
    import book_review_desk as ui
    import ordered_desk as ordered
    import sequence_desk
    import research_desk
    from catalog.services.research import book_review as br, book_compilation as bc
    from django.contrib.auth import get_user_model
    watch,budget = limited(store,check)
    items,access,_,_,preview,edits,_,fresh = sources(watch)
    users = get_user_model().objects.filter(is_active=True)
    admin = users.get(username="stl-test-admin")
    reader = users.get(username="stl-test-reader")
    branch,receipt = ordered.compilation(ordered.latest())
    knowledge = desk.last(BASE/br.STATUS)
    state = ui.artifact(knowledge["checkpoint"])
    valid(len(items)==58 and receipt["origin"]["preview"]==preview and
          receipt["origin"]["edits"]==key(edits) and state["source"]==branch["checkpoint"], "source")
    visible = state["result"]["units"].keys()
    raw = dict(op="researchDesk", discourse=True, view="sequence", section="continuous",
               mode="book_review",query="",focus="all")
    files = [Path(__file__),*(Path(m.__file__) for m in (br,ui,ordered,sequence_desk,research_desk)),
             Path(ui.__file__).parent/"build.py",Path(ui.__file__).parent/"Sources/ResearchDesk.swift"]
    code = {p.name:sha(p) for p in files}
    signature = key([VERSION,code,knowledge])
    real = ui.authorized_volume
    negative = Counter()
    def current():
        watch()
        fresh()
        valid(desk.last(BASE/bc.STATUS)==branch and desk.last(BASE/br.STATUS)==knowledge,"changed")
    def call(eds, who=admin, **overrides):
        watch()
        seen = set()
        def observe(item, statuses, guard):
            ed = item["edition"]
            valid(ed in eds and ed not in seen,"outside_selection")
            seen.add(ed)
            def checked():
                watch()
                guard()
            return real(item,statuses,checked)
        start = monotonic()
        with patch.object(ui,"authorized_volume",side_effect=observe):
            payload = research_desk.serve(who,dict(raw,editions=eds,**overrides))
        elapsed = round((monotonic()-start)*1000)
        watch()
        decode(payload)
        valid(all(p["edition"] in eds for b in payload["blocks"] for p in b["proofs"]), "escaped")
        watch()
        return payload,elapsed

    def refuse(eds, who=admin, **overrides):
        try:
            call(eds,who,**overrides)
        except (PermissionError,ValueError) as exc:
            valid(str(exc) not in ("outside_selection","escaped","held") and
                  not str(exc).startswith("decode_"),"unrelated_failure")
            negative["rejected"]+=1
            return
        raise ValueError("unexpected_admission")

    current()
    ids = [i["edition"] for i in items]
    opening,_ = call([])
    pilots = [v["id"] for v in opening["shelf"] if v["pilot"]]
    valid(set(ids)=={v["id"] for v in opening["shelf"]} and not opening["blocks"]
          and len(pilots)>=2,"shelf")
    refuse(pilots[:1],reader)
    refuse(pilots[:3])
    refuse(pilots[:1]*2)
    refuse(pilots[:1],decision={})
    refuse(pilots[:1],focus="other")
    refuse(pilots[:1],focus=[])
    refuse(pilots[:1],mode="units")
    refuse(["no-such-edition"])
    with patch.object(ui,"last",return_value={}):
        refuse(pilots[:1])
    first,_ = call(pilots[:2])
    cursor = first["cursor"]
    token = [cursor[k] for k in ("ordinal","edition","stamp")]
    refuse(pilots[:2],cursor=token,focus="scope")
    refuse(pilots[:2],cursor=token,query="other")
    refuse(pilots[:1],cursor=token)
    refuse(pilots[:2],cursor=[token[0]+1,*token[1:]])
    next_page,_ = call(list(reversed(pilots[:2])),cursor=token)
    valid(next_page["stamp"]==first["stamp"] and next_page["blocks"]
          and {b["id"] for b in next_page["blocks"]}.isdisjoint(b["id"] for b in first["blocks"]),
          "bad_next")

    def audit(item):
        ed = item["edition"]
        row = ui.artifact(receipt["books"][ed])
        stats = Counter(books=1)
        groups = {}
        if row["entry"]["bindings"]:
            volume, records, _, _ = reopen(item,access,row,watch)
            groups = expected(volume,records,visible,br.VERSION)
            stats["compiled"] += 1
            del volume,records
        valid((ed in pilots)==bool(row["summary"]["counts"]["drafts"]),"shelf_state")
        replies,times = [],[]
        for focus in br.FOCUS if groups else ["all"]:
            remaining = dict(groups.get(focus,{}))
            cursor = None
            while True:
                opts = dict(focus=focus)
                if cursor:
                    opts["cursor"] = [cursor[k] for k in ("ordinal","edition","stamp")]
                payload,ms = call([ed],**opts)
                replies.append(key(payload))
                times.append(ms)
                valid(len(payload["blocks"])==min(len(remaining),6),"bad_page")
                for block in payload["blocks"]:
                    pid,units,expected_proofs = remaining.pop(block["id"])
                    proof = Counter((p["edition"],p["url"],p["page"],p["start"],p["end"],p["exact"])
                                    for p in block["proofs"])
                    valid(proof==expected_proofs and all(u["statement"] in block["text"] and
                          u["question"] in block["text"] for u in units),"wrong_card")
                    if pid:
                        valid("共引原文" in block["proofs"][0]["role"], "no_origin")
                        for u in units:
                            role, = [e["role"] for e in u["evidence"] if e["ref"]["id"]==pid]
                            valid(br.ROLES[role]+"〔1〕" in block["text"],"different_role")
                    if focus=="all":
                        stats["units"] += len(units)
                    stats[focus] += 1 if pid else len(units)
                    stats["pieces"] += len(block["proofs"])
                    stats["cards"] += 1
                cursor = payload.get("cursor")
                valid(bool(cursor)==bool(remaining),"lost_page")
                if not cursor:
                    break
                if len(times)%4==0:
                    current()
                    sleep(.25)
        return dict(edition=ed,counts=dict(stats),times=times,replies=replies)

    stats,times,proofs = Counter(),[],[]
    for n,item in enumerate(items,1):
        current()
        uid = key([signature,item["edition"]])
        row = store.step(VERSION,uid,lambda:audit(item),current)
        valid(row["edition"]==item["edition"],"wrong_cached_edition")
        stats.update(row["counts"])
        times.extend(row["times"])
        proofs.append([uid,key(row)])
        if n%4==0 or n==len(items):
            budget.measure(0,"reviewed")
            print("editions",n,"cards",stats["cards"],"requests",len(times),flush=True)
            sleep(.3)
    expected_counts = state["counts"]
    valid(all(stats[k]==expected_counts[src] for k,src in (("roles","multiple_roles"),("shared","shared"),
              ("all","active"),("scope","no_scope"),("revisit","revisit"))), "different_review_counts")
    current()
    times.sort()
    report = dict(protocol=VERSION,checkpoint=knowledge["checkpoint"],code=code,
                  counts=dict(stats),rejected=negative["rejected"],receipts=proofs,requests=len(times),
                  p50_ms=times[ceil(len(times)*.5)-1],p95_ms=times[ceil(len(times)*.95)-1],
                  elapsed_scope="single-edition handler with resource checks, excluding Swift decode",
                  academic_accuracy=None)
    stamp = key(report)
    store.put(stamp,report)
    valid(store.get(stamp)==report,"missing_review_receipt")
    print("checked",stamp,dict(stats),len(times),negative["rejected"],report["p50_ms"],report["p95_ms"])


if __name__=="__main__":
    safe(lambda:guarded("review-check",verify))

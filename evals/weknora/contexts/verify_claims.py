"""Audit fixed claims against original content and the actual Mac route, with no generation."""
from collections import Counter
import json
from pathlib import Path

from d2_discourse_plan import guarded,key,safe,sha,valid
from d2_ordered_units import BASE,MODEL,desk
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from contexts.measure import costs


QUERY = "#补读核引 原稿"


def inspect(book,args,binding,off,checks):
    """Independently infer the expected page intervals and role labels from the raw response."""
    from catalog.services.research import context_review as cr
    from catalog.services.academic_wiki import page_link
    import ordered_units_desk as ui
    _,rows,record,entry,old,second,fetch = args
    req,codes,parts = cr.prepare(*args,withdrawn=off)
    result = cr.result(*args,binding,withdrawn=off)
    unit = entry["unit"]
    text,original = cr.review.oc.clauses.sections(book,rows[record["start"]:record["stop"]])
    valid(req[2]["正文"]==text and parts==original and req[2]["待查说法"]==unit["statement"] and
          set(req[2])=={"待查说法","判读表","判读含义","分句表","发言表","语气表","前文","正文","后文"},
          "changed_focus")
    focus = {p["id"] for p in record["coverage"]}
    context = {("前文" if i==0 else "后文"):r for i,r in enumerate(record["context"]) if r["id"] not in focus}
    for side in ("前文","后文"):
        valid(req[2][side]==("".join(book.verify(context[side])) if side in context else ""),"incomplete_context")
    for revoked in (old["failure"],second["failure"],req[0],unit["id"],next(iter(parts.values()))[1]["id"]):
        try:
            cr.result(*args,binding,withdrawn=off|{revoked})
        except ValueError as exc:
            valid(str(exc) in {"inactive_failure","not_twice_incomplete","withdrawn",
                               "different_review","inactive_clause"},"wrong_revocation")
            checks["withdrawals"] += 1
        else:
            raise ValueError("survived_revocation")
    prior = {p["ref"]["id"]:p["role"] for p in unit["evidence"] if p["role"]!="context"}
    hints = [unit["question"],unit["statement"]]
    if result:
        raw = fetch(req[0],binding["response"])["reply"]
        valid(not any(result[k] for k in ("speaker_verified","publication_eligible","retrieval_eligible"))
              and result["state"]=="machine_recheck" and result["approval"]=="unreviewed"
              and result["unit"]==unit["id"] and result["record"]==record["id"]
              and result["grade"]==req[2]["判读表"][raw["判读"]]
              and result["suggested_voice"]==req[2]["发言表"][raw["发言身份"]]
              and result["stance"]==req[2]["语气表"][raw["语气"]]
              and len(result["clauses"])==len(original),"wrong_answer")
        hints.extend([result["grade"],result["suggested_voice"],result["stance"]])
        hints.extend(ui.FLAGS[f] for f in result["flags"])
    expected = []
    def add(ref,label):
        parts = book.verify(ref)
        for seg,exact in zip(ref["segments"],parts,strict=True):
            expected.append((ref["edition"],seg["page_number"],seg["start"],seg["end"],exact,
                             page_link(dict(ref,segments=[seg])),label))
            checks["pieces"] += 1
    for n,(code,(_,ref,parent)) in enumerate(original.items()):
        earlier = prior.get(ref["id"])
        left = ui.REVIEW_ROLES[earlier] if earlier else "未选"
        if result:
            role = codes[raw["分句"][code]]
            speaker,scope = raw["发言位置"]==code,raw["范围位置"]==code
            valid(result["clauses"][n]==dict(ref=ref,parent=parent["id"],role=role,prior=earlier,
                  speaker=speaker,scope=scope),"changed_clause")
            checks["assessed"] += 1
            checks["speaker_marks"] += speaker
            checks["scope_marks"] += scope
            label = f"{code} · {left} → {ui.REVIEW_ROLES[role]}"
            if speaker:
                label += " · 发言者线索"
            if scope:
                label += " · 范围线索"
        else:
            label = f"{code} · 初稿{left}"
        add(ref,label)
    for side,ref in context.items():
        add(ref,side+" · 仅供理解")
    status = {"reviewed":"机器复读 · 待核","pending":"尚未核查","incomplete":"核查回复截断"}[binding["state"]]
    card = (key([cr.VERSION,record["id"],unit["id"],binding]),status,hints,expected)
    job = (cr.VERSION,{"reviewed":"saved","incomplete":"failed","pending":"pending"}[binding["state"]],req[-1])
    return card,job,result


def routes(watch,expected,checks):
    from django.contrib.auth import get_user_model
    from d2_desk_decode import decode
    import research_desk as ui
    users = get_user_model().objects.filter(is_active=True)
    admin,reader = (users.get(username="stl-test-"+s) for s in ("admin","reader"))
    def request(selected,user=admin,**opts):
        watch()
        payload = dict(op="researchDesk",view="sequence",section="continuous",mode="units",
                       discourse=True,query=QUERY,editions=selected)
        payload.update(opts)
        result = ui.serve(user,payload)
        decode(result)
        checks["decoded"] += 1
        watch()
        return result
    def reject(reason,*args,**kwargs):
        try:
            request(*args,**kwargs)
        except (PermissionError,ValueError) as exc:
            valid(isinstance(exc,PermissionError) if reason=="reader" else str(exc)==reason,"wrong_rejection")
            checks["denied"] += 1
        else:
            raise ValueError("admitted")
    scope = sorted(expected)
    valid(len(scope)==4 and not request([])["blocks"],"wrong_scope")
    reject("reader",scope[:1],reader)
    reject("request",scope[:1],decision={})
    reject("request",scope[:3])
    tested = False
    for pair in [[ed] for ed in scope]+[scope[:2],scope[2:]]:
        pending = [x for ed in pair for x in expected[ed]]
        cursor = None
        while True:
            data = request(pair,cursor=cursor)
            blocks = data["blocks"]
            valid(len(blocks)==min(6,len(pending)),"bad_page")
            for block in blocks:
                uid,status,hints,proofs = pending.pop(0)
                valid(block["id"]==uid and block["kind"]==status and not block.get("judgment") and
                      all(h in block["text"] for h in hints) and
                      [(p["edition"],p["page"],p["start"],p["end"],p["exact"],p["url"],p["role"])
                       for p in block["proofs"]]==proofs,"different_card")
                checks["cards"] += 1
            valid(bool(pending)==bool(data["cursor"]),"lost_cursor")
            if not pending:
                break
            cursor = [data["cursor"][k] for k in ("ordinal","edition","stamp")]
            if not tested:
                reject("stale_cursor",pair,cursor=cursor,query="#补读核引")
                reject("stale_cursor",pair,cursor=[*cursor[:2],"0"*64])
                tested = True
    valid(checks["cards"]==2*sum(map(len,expected.values())),"missing_display")
    checks["cursor_exercised"] = tested


def audit(check,store):
    import chapter_thread_desk as app
    from catalog.services.research import context_review as cr
    retry,rr = cr.retry,cr.retry.rr
    watch,budget = limited(store,check)
    items,access,manifest,stages,preview,edits,off,fresh = sources(watch)
    stage = stages[-1]
    first,report = app.ui.reread_head(dict(checkpoint=preview),stage)
    parent,recovery = app.ui.retry_head(first,report)
    head,data = app.ui.claim_head(parent,recovery)
    valid(data and report["edits"]==key(edits) and data["model"]==MODEL,"wrong_sources")
    expected,jobs = {},{}
    checks,stats = Counter(),Counter()
    for item in items:
        ed = item["edition"]
        if ed not in report["books"]:
            continue
        fresh()
        cards = expected[ed] = []
        book = app.authorized_volume(item,access,watch)
        records,view = app.ui.rebuild(book,manifest[ed],stage,watch)
        atlas = app.artifact(manifest[ed]["atlas"])
        queue = app.artifact(stage[3]["index"][ed]["queue"])
        seen = set()
        for record,rows,_ in rr.rc.windows(book,atlas,queue,records,view,watch):
            rid = record["id"]
            if rid not in data["books"][ed]:
                continue
            valid(rid not in seen,"duplicate_record")
            seen.add(rid)
            group = data["books"][ed][rid]
            valid(group.keys()=={e["unit"]["id"] for e in record["entries"]},"missing_claims")
            old,second = report["books"][ed][rid],recovery["books"][ed][rid]
            valid(not store.get(old["input"]) and not store.get(second["input"]),"conflicting_receipts")
            stats["records"] += 1
            if not group:
                stats["without_claims"] += 1
            for entry in record["entries"]:
                watch()
                binding = group[entry["unit"]["id"]]
                handle = binding["input"]
                valid(handle not in jobs and bool(store.get(handle))==(binding["state"]=="reviewed"),
                      "missing_answer")
                args = (book,rows,record,entry,old,second,app.artifact)
                card,job,value = inspect(book,args,binding,off,checks)
                cards.append(card)
                jobs[handle] = job
                stats[binding["state"]] += 1
                if value:
                    stats[value["grade"]] += 1
                    stats.update(value["flags"])
                    stats["clauses"] += len(value["clauses"])
        valid(seen==data["books"][ed].keys(),"missing_record")
        budget.measure(len(cards),"verify")
    valid(dict(stats)==data["counts"],"counts_changed")
    routes(watch,expected,checks)
    def lines(path):
        valid(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077,"unsafe_log")
        with path.open() as f:
            for i,row in enumerate(f):
                if not i%1500:
                    watch()
                yield json.loads(row)
    meter = None
    if stats["reviewed"]+stats["incomplete"]:
        totals,stamp = costs(lines(BASE/"artifacts/jobs.jsonl"),lines(BASE/"discourse-1/model.jsonl"),jobs)
        meter = dict(totals={k:dict(v) for k,v in totals.items()},calls=stamp)
    fresh()
    valid(all(desk.last(BASE/m.STATUS)==h for m,h in ((rr,first),(retry,parent),(cr,head))),"stale")
    proof = dict(checkpoint=head["checkpoint"],counts=data["counts"],checks=dict(checks),meter=meter,
                 human_review=None,cards=key(expected),code={p.name:sha(p) for p in
                 (Path(__file__),Path(app.ui.__file__),Path(cr.__file__),Path(costs.__code__.co_filename))})
    uid = key(proof)
    store.put(uid,proof)
    valid(key(store.get(uid))==uid,"lost_receipt")
    print("proof",uid,dict(checks),meter,flush=True)


if __name__=="__main__":
    safe(lambda:guarded("verify-claims",audit))

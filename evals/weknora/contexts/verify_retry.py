"""Independent per-clause and Mac route checks for a completed correction-free reading plan."""
from collections import Counter,defaultdict
from pathlib import Path
from time import sleep

from d2_discourse_plan import guarded,key,safe,sha,valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from d2_work import desk,BASE

MENU = ("","归属","范围","用法","选段","多稿","重试")


def group_by_address(book,reading):
    index = defaultdict(list)
    for i,entry in enumerate(reading["entries"],1):
        u = entry["unit"]
        valid(u["id"]==key({k:v for k,v in u.items() if k!="id"}) and
              u["state"]=="machine_candidate" and u["approval"]=="unreviewed" and
              not any(u[f] for f in ("retrieval_eligible","publication_eligible","speaker_verified")),
              "unverified_unit")
        for use in u["evidence"]:
            if use["role"]=="context":
                continue
            ref = use["ref"]
            book.verify(ref)
            location = tuple((s["page_number"],s["start"],s["end"]) for s in ref["segments"])
            index[location].append((i,use["role"],u["suggested_voice"],u["stance"],u["scope"]))
    return index


def basis_changes(before,after,counts):
    """Only a one-to-one match on the entire supporting set permits field comparisons."""
    def grouped(reading):
        result = defaultdict(list)
        for entry in reading["entries"]:
            u = entry["unit"]
            group = tuple(sorted(p["ref"]["id"] for p in u["evidence"] if p["role"]=="supports"))
            valid(group,"missing_basis")
            result[group].append(u)
        return result
    initial,latest = grouped(before),grouped(after)
    for premise in initial.keys()|latest.keys():
        left,right = initial.get(premise,[]),latest.get(premise,[])
        if len(left)!=1 or len(right)!=1:
            counts["unpaired"] += 1
            continue
        a,b = left[0],right[0]
        counts["paired"] += 1
        counts["question_changed"] += int(a["question"]!=b["question"])
        for field in ("suggested_voice","stance"):
            if a[field]!=b[field]:
                counts[field+" "+a[field]+" → "+b[field]] += 1
        if a["scope"]!=b["scope"]:
            counts["scope_text_changed" if a["scope"] and b["scope"] else
                   "scope_added" if b["scope"] else "scope_missing"] += 1


def compare(before,after,counts):
    flags = set()
    for addr in before.keys()|after.keys():
        a,b = before.get(addr,[]),after.get(addr,[])
        counts["intervals"] += 1
        counts["cross_page"] += int(len({p for p,_,_ in addr})>1)
        if max(len(a),len(b))>1:
            flags.add("多稿")
            counts["multiple"] += 1
        if not (a and b):
            flags.add("选段")
            counts["only_before" if a else "only_after"] += 1
            continue
        counts["both"] += 1
        for n,(category,field) in enumerate((("用法","role"),("归属","voice"),("范围","stance"),("范围","scope")),1):
            if {t[n] for t in a}!={t[n] for t in b}:
                flags.add(category)
                counts[field] += 1
    return flags


def desk_checks(watch,expected,totals):
    from django.contrib.auth import get_user_model
    import research_desk as ui
    from d2_desk_decode import decode
    admin,reader = (get_user_model().objects.get(username="stl-test-"+s,is_active=True)
                    for s in ("admin","reader"))
    def request(selected,query,user=admin,**opts):
        watch()
        payload = dict(discourse=True,view="sequence",section="continuous",mode="units",
                       query=query,editions=selected,**opts)
        result = ui.serve(user,dict(payload,op="researchDesk"))
        decode(result)
        totals["decoded"] += 1
        watch()
        return result
    def deny(reason,*args,**opts):
        try:
            request(*args,**opts)
        except (PermissionError,ValueError) as error:
            valid(isinstance(error,PermissionError) if reason=="reader" else str(error)==reason,"wrong_denial")
            totals["denied"] += 1
        else:
            raise ValueError("admitted")
    ids = sorted(expected)
    valid(len(ids)==4,"wrong_pilot")
    prefix = "#补读核引"
    deny("reader",ids[:1],prefix,user=reader)
    deny("request",ids[:1],prefix,decision={})
    deny("request",ids[:3],prefix)
    valid(not request([],prefix)["blocks"],"unspecified_edition")
    bad_cursor = False
    for flag in MENU:
        query = (prefix+" "+flag).strip()
        count = 0
        for i in (0,2):
            pair = ids[i:i+2]
            wanted = [digest for ed in pair for digest in expected[ed][flag]]
            cursor = None
            have = []
            while True:
                result = request(pair,query,cursor=cursor)
                totals["batches"] += 1
                cards = result["blocks"]
                valid(len(cards)<=6,"overflow")
                have.extend(key(c) for c in cards)
                valid(have==wanted[:len(have)],"different_filter")
                if not result["cursor"]:
                    break
                valid(cards and len(have)<len(wanted),"stalled")
                cursor = [result["cursor"][k] for k in ("ordinal","edition","stamp")]
                if not bad_cursor:
                    deny("stale_cursor",pair,"#补读对照",cursor=cursor)
                    deny("stale_cursor",pair,prefix+" 重试",cursor=cursor)
                    deny("stale_cursor",pair[:1],query,cursor=cursor)
                    bad_cursor=True
                sleep(.3)
            valid(have==wanted and len(have)==len(set(have)),"missing_card")
            count+=len(have)
        print("filter",flag or "全部",count,flush=True)
    valid(bad_cursor,"pagination_not_exercised")


def audit(check,store):
    import chapter_thread_desk as app
    from catalog.models import Work
    from catalog.services.research import context_retry as retry, context_changes as changes
    rr = retry.rr
    watch,budget = limited(store,check)
    items,access,manifest,stages,preview,edits,off,fresh = sources(watch)
    stage = stages[-1]
    first,report = app.ui.reread_head(dict(checkpoint=preview),stage)
    head,recovery = app.ui.retry_head(first,report)
    valid(report and report["edits"]==key(edits) and recovery and not report["counts"].get("pending"),
          "wrong_original")
    expected,totals = {},Counter()
    evidence = {"first":Counter(),"retry":Counter()}
    paired = {"first":Counter(),"retry":Counter()}
    matches = Counter()
    unfinished = []
    for item in items:
        ed = item["edition"]
        if ed not in report["books"]:
            continue
        fresh()
        book = app.authorized_volume(item,access,watch)
        title = Work.objects.get(pk=item["work"]).title
        records,view = app.ui.rebuild(book,manifest[ed],stage,watch)
        atlas = app.artifact(manifest[ed]["atlas"])
        queue = app.artifact(stage[3]["index"][ed]["queue"])
        dest = expected[ed] = {flag:[] for flag in MENU}
        for r,rows,_ in rr.rc.windows(book,atlas,queue,records,view,watch):
            original = report["books"][ed].get(r["id"])
            if not original:
                continue
            watch()
            branch = "first"
            corrected = None
            first_req,added = rr.prepare(book,rows,r,withdrawn=off)
            reply = rr.reopen(book,rows,r,original,app.artifact,withdrawn=off)
            flags = set()
            if original["state"]=="incomplete":
                flags.add("重试")
                branch = "retry"
                corrected = recovery["books"][ed][r["id"]]
                new_req,extra = retry.prepare(book,rows,r,original,app.artifact,withdrawn=off)
                valid(new_req[1:4]==first_req[1:4] and first_req[-1]<new_req[-1]==1200 and
                      extra==added and new_req[0]!=first_req[0] and not store.get(first_req[0]),"confound")
                reply = retry.reopen(book,rows,r,original,corrected,app.artifact,withdrawn=off)
                valid(bool(reply)==bool(store.get(new_req[0])),"unreconciled")
                for dependency in (original["failure"],original["input"],new_req[0]):
                    try:
                        retry.reopen(book,rows,r,original,corrected,app.artifact,withdrawn=[dependency])
                    except ValueError as exc:
                        valid(str(exc) in {"withdrawn","inactive_failure","inactive_retry"},"wrong_revocation")
                        totals["withdrawals"] += 1
                    else:
                        raise ValueError("used_withdrawn")
            if reply:
                counts = evidence[branch]
                counts.update(complete=1,drafts=len(reply["entries"]),holds=len(reply["holds"]))
                basis_changes(r,reply,paired[branch])
                flags |= compare(group_by_address(book,r),group_by_address(book,reply),counts)
            else:
                status = (corrected or original)["state"]
                totals[status] += 1
                missing = rows[r["start"]:r["stop"]]
                lengths = [sum(map(len,book.verify(item.proof))) for item in missing]
                texts,parts = rr.oc.clauses.sections(book,missing)
                valid(texts==first_req[2]["原文"] and len(lengths)>0,"partial_focus")
                unfinished.append(dict(state=status,sentences=len(lengths),chars=sum(lengths),
                                       longest=max(lengths),clauses=len(parts),
                                       prior=len(r["entries"]),split_possible=len(lengths)>1))
            totals["requests"] += 1
            for flag in MENU:
                query = ("#补读核引 "+flag).strip()
                block = app.ui.change_card(book,title,r,original,reply,added,view,query,corrected)
                valid(bool(block)==(not flag or flag in flags),"wrong_filter")
                if not block:
                    continue
                dest[flag].append(key(block))
                matches[flag or "全部"] += 1
                if flag:
                    valid(changes.FILTERS[query] in block["text"] or flag=="重试","missing_reason")
                else:
                    for p in block["proofs"]:
                        valid(p["edition"]==ed and p["exact"]==book.pages[p["page"]-1].text[p["start"]:p["end"]]
                              and p["url"]==app.page_link(dict(asset=item["asset"],rev=item["rev"],
                                               segments=[dict(page_number=p["page"])])),"wrong_source")
                        totals["pieces"] += 1
        valid(len(dest[""])==len(report["books"][ed]),"missing_reading")
        budget.measure(totals["requests"],"verify")
    valid(evidence["first"]["complete"]==report["counts"]["compared"] and
          evidence["retry"]["complete"]==recovery["counts"].get("compared",0) and
          totals["requests"]==25 and totals["withdrawals"]==3*report["counts"]["incomplete"],"missing")
    desk_checks(watch,expected,totals)
    fresh()
    valid(first==desk.last(BASE/rr.STATUS) and head==desk.last(BASE/retry.STATUS),"changed")
    paths = [Path(__file__),Path(app.ui.__file__),Path(retry.__file__),Path(changes.__file__)]
    data = dict(original=first["checkpoint"],retry=head["checkpoint"],lookup=key(expected),
                evidence=evidence,paired=paired,matches=matches,checks=totals,code={p.name:sha(p) for p in paths},
                unfinished=unfinished,human_review=None)
    rid = key(data)
    store.put(rid,data)
    valid(store.get(rid)==data,"changed_receipt")
    print("audit",rid,dict(totals),evidence,flush=True)
    print("by identical basis",paired,flush=True)
    print("unfinished",unfinished,flush=True)


if __name__=="__main__":
    safe(lambda:guarded("verify-context-retry",audit))

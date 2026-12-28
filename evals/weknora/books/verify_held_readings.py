"""Audit missing early direct quotations without using questions or changing a retrieval path."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic, sleep

from contexts.session import protected, safe
from d2_desk_decode import decode
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_four import summary
from d2_scholar_trial import limited
from d2_work import shelf


def verify(check,store,checkpoint):
    import book_review_desk as review
    import compiled_sources_desk as ui
    import research_desk, route_desk
    from catalog.services.academic_wiki import page_link
    from catalog.services.research import held_readings as held, scan_queue
    from catalog.services.retrieval.argument_reading import verify_reading
    from django.contrib.auth import get_user_model
    from django.db import connection
    from reading.academic_reference import research_reference

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        valid(c.fetchone()[0]=="on","not_readonly")
    watch,budget = limited(store,check)
    admin,reader = (get_user_model().objects.get(username="stl-test-"+n,is_active=True)
                    for n in ("admin","reader"))
    items,_,fresh = shelf(watch)
    manifest = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    access,books = ui.allowed(ui.current_operator(admin),manifest,[])
    snapshot,state = ui.latest(),ui.heads()
    branch,receipt = ui.compilation(snapshot)
    visible = ui.eligible(state)
    active = ui.artifact(state[1]["checkpoint"])["result"]["units"].keys()
    policy = ui.artifact(state[-1]["checkpoint"])
    pointer,index = desk.last(BASE/ui.STATUS),ui.artifact(checkpoint)
    valid(pointer["checkpoint"]==checkpoint and branch==state[0] and len(books)==58 and
          books.keys()=={i["edition"] for i in items}==index["volumes"].keys(),"wrong_scope")
    old = ui.artifact(route_desk.CATALOGUE)
    root = Path(ui.__file__).parent
    def signature():
        return [sha(Path(f)) for f in (__file__,held.__file__,review.__file__,scan_queue.__file__,
                research_desk.__file__,root/"sequence_desk.py",root/"Sources/ResearchDesk.swift")]+[ui.signature()]
    code = signature()
    def current():
        watch()
        fresh()
        ui.validate(index,state,ui.active_generation(),ui.signature())
        valid(state==ui.heads() and pointer==desk.last(BASE/ui.STATUS) and
              ui.allowed(ui.current_operator(admin),manifest,[])==(access,books),"moved")

    base=dict(op="researchDesk",discourse=True,section="continuous",view="sequence",
              mode="book_review",focus="held_sources")
    stats,elapsed,covered = Counter(),[],set()
    controls,lines,leaves,groups = {},set(),set(),set()
    def request(ids,query="",**more):
        watch()
        t = monotonic()
        result = research_desk.serve(admin,dict(base,editions=ids,query=query,**more))
        elapsed.append(round(1000*(monotonic()-t),2))
        decode(result)
        valid({b["id"] for b in result["shelf"]}==books.keys() and
              all(p["edition"] in ids for b in result["blocks"] for p in b["proofs"]),"scope_leak")
        return result

    def inspect(ed):
        row = ui.artifact(receipt["books"][ed])
        old_part = ui.artifact(*old["entries"][ed])
        current_part = ui.artifact(index["volumes"][ed]["handle"])
        valid(row["edition"]==ed==current_part["edition"]==old_part["edition"] and
              old_part["snapshot"]==row["entry"]["snapshot"] and
              books[ed]["revision"]==current_part["revision"],"different_edition")
        prior = defaultdict(set)
        for path in old_part["paths"]:
            if path["edge"] is None:
                prior[path["end"]].add(path["unit"])
        missing = prior.keys()-current_part["positions"].keys()
        stats.update(editions=1,early=len(prior),absent=len(missing))
        if not row["summary"]["counts"]["drafts"]:
            valid(not prior,"missing_book")
            return
        records=[]
        view=review.reopen(books[ed],access,row,snapshot[1]["index"][ed],active,watch,records)
        cases,pages=scan_queue.evidence(view,records,ui.artifact,watch)
        valid({mid:key(case) for mid,case in cases.items()}==
              {mid:policy["cases"][mid] for mid in policy["by_edition"].get(ed,[])},"changed_cases")
        lost=defaultdict(dict)
        expected={}
        for uid,uses,inputs in held.reasons(view,records,policy,pages,watch):
            valid(uid not in covered and uid not in current_part["groups"] and uid not in visible,"stale_path")
            covered.add(uid)
            stats["drafts"]+=1
            why=held.primary(uses)
            stats["draft_"+why]+=1
            controls.setdefault(why,ed)
            groups.add(tuple(sorted(ref["id"] for _,ref,_,_ in inputs)))
            proofs=[]
            for ref,role,why in uses:
                pid=ref["id"]
                if pid in missing and uid in prior[pid]:
                    valid(old_part["positions"][pid]["proof"]==ref,"different_early_quote")
                    lost[pid][uid]=why
                stats["use_"+why]+=1
                proofs.append((ref,ui.book_review.ROLES[role]+" · "+held.CAUSES[why]))
            for cited,ref,alerts,flagged in inputs:
                lines.add(ref["id"])
                leaves.update(s["page_id"] for s in ref["segments"])
                stats["input_uses"]+=1
                proofs.append((ref,"选段所在原句" if cited else "输入语境，未用作引据"))
            # Compare by exact source ranges. No machine text or references are persisted.
            segments=[]
            for ref,role in proofs:
                texts=verify_reading(view.book,ref,lambda r:research_reference(admin,view.book,r),watch)
                segments.extend((s["page_number"],s["start"],s["end"],literal,
                                page_link(dict(ref,segments=[s])),role)
                                for s,literal in zip(ref["segments"],texts,strict=True))
            identity=key(segments)
            expected.setdefault(identity,[]).append(uid)
        for pid in missing:
            valid(lost[pid].keys()==prior[pid],"unexplained_early_quote")
            modes=set(lost[pid].values())
            stats["missing_"+(next(iter(modes)) if len(modes)==1 else "multiple")]+=1
        if not expected:
            return
        stats["affected_books"]+=1
        result = request([ed])
        order=iter(value for _,value in sorted((uid,value) for value,uids in expected.items() for uid in uids))
        seen=set()
        while True:
            valid(result["blocks"],"empty_page")
            for card in result["blocks"]:
                valid(card["id"] not in seen and "暂缓复用" in card["kind"],"invalid_card")
                seen.add(card["id"])
                segments=[]
                for p in card["proofs"]:
                    role=p["role"]
                    if role.startswith(("选段所在原句 · ","输入语境，未用作引据 · ")):
                        role=role.partition(" · ")[0]
                    segments.append((p["page"],p["start"],p["end"],p["exact"],p["url"],role))
                match=expected.get(key(segments))
                valid(match and key(segments)==next(order,None),"wrong_evidence_or_order")
                match.pop()
                stats.update(cards=1,locations=len(segments))
            if not result["cursor"]:
                break
            current()
            result=request([ed],cursor=[result["cursor"][k] for k in ("ordinal","edition","stamp")])
            stats["turns"]+=1
        valid(not any(expected.values()),"missing_card")
        return ed

    current()
    valid(not request([])["blocks"],"wide_open")
    affected=[]
    for n,item in enumerate(items,1):
        ed=inspect(item["edition"])
        if ed:
            affected.append(ed)
        if n%2==0:
            current()
            budget.measure(0,"verify-held-readings")
            print("editions",n,"cards",stats["cards"],flush=True)
            sleep(.2)
    valid(covered==active-visible and stats["drafts"]==stats["cards"] and affected,"wrong_total")
    stats.update(input_lines=len(lines),input_pages=len(leaves),combinations=len(groups))
    for tag,why in held.FILTERS.items():
        if why in controls:
            result=request([controls[why]],tag)
            valid(result["blocks"] and all(b["kind"]=="暂缓复用 · "+held.CAUSES[why]
                  for b in result["blocks"]),"bad_filter")
            stats["filters"]+=1
    a=affected[0]
    pair=request(affected[:2])
    page=pair["blocks"][0]["proofs"][0]["page"]
    match=request(affected[:2],str(page))
    valid(match["blocks"] and all(any(p["page"]==page for p in card["proofs"])
          for card in match["blocks"]),"wrong_filter")
    for user,ids,extra,why in ((reader,[a],{},None),(admin,[a,a],{},"request"),
                               (admin,["invalid"],{},"unavailable_source"),
                               (admin,[a],{"cursor":[0,a,"stale"]},"stale_cursor")):
        try:
            research_desk.serve(user,dict(base,editions=ids,query="",**extra))
        except PermissionError:
            valid(why is None,"unexpected_denial")
        except ValueError as exc:
            valid(why and str(exc)==why,"wrong_failure")
        else:
            raise ValueError("unsafe_read")
        stats["rejected"]+=1
    current()
    valid(signature()==code,"changed_program")
    report=dict(index=checkpoint,old=route_desk.CATALOGUE,code=code,counts=dict(stats),ms=summary(elapsed),
                budget=budget.key,model_calls=0,academic_acceptance=None,publication=False)
    stamp=key(report)
    store.put(stamp,report)
    current()
    valid(ui.artifact(stamp)==report,"lost_receipt")
    print("verified-holds",stamp,dict(stats),report["ms"],flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("checkpoint")
    args=cli.parse_args()
    safe(lambda:protected("verify-held-readings",False,lambda c,s:verify(c,s,args.checkpoint)))

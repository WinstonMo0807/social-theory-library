"""Check new machine drafts through the private packaged operator path. Save aggregate counts only."""
from argparse import ArgumentParser
from collections import Counter
import os
from pathlib import Path
import subprocess
import sys


def run(checkpoint):
    root = Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
    if (root.name!="Resources" or root.parent.name!="Contents" or root.parent.parent.name!="STL-Review.app"
            or not root.is_relative_to(Path(os.environ["DEST"]).resolve())):
        raise ValueError("expected_isolated_candidate")
    subprocess.run(["codesign","--verify","--strict",str(root.parent.parent)],check=True)
    # The trial bootstrap imports compilation_status before setting up Django.
    sys.path.insert(0,str(root))
    import compilation_status
    from scholar.verify_desk import packaged, valid, sha
    from d2_desk_decode import decode

    def exercise(check,store,study,directory):
        sys.path.insert(0,str(root))
        from django.contrib.auth import get_user_model
        from django.db import connection
        import increment_desk as ui, research_desk as app, sequence_desk, book_review_desk
        from catalog.services.research import increment_review as review, reading_attribution, scope_evidence
        from catalog.services.academic_reading import digest
        from time import monotonic
        from collections import defaultdict
        modules=(ui,app,sequence_desk,review,ui.sources,book_review_desk,reading_attribution,
                 scope_evidence,compilation_status)
        valid(all(Path(m.__file__).resolve().is_relative_to(root) for m in modules),"outside_candidate")
        with connection.cursor() as cursor:
            cursor.execute("show transaction_read_only")
            valid(cursor.fetchone()[0]=="on","not_readonly")
        admin,reader=[get_user_model().objects.get(is_active=True,username="stl-test-"+name)
                      for name in ("admin","reader")]
        state=ui.sources.heads()
        history=ui.recent(ui.BASE/ui.sources.STATUS,6)
        valid(len(history)==7 and history[0]["checkpoint"]==checkpoint,"wrong_snapshot")
        index=ui.artifact(checkpoint)
        valid(digest(index)==checkpoint and [a["checkpoint"] for a in state]==index["heads"],"moved_index")
        manifest=ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
        status,books=ui.allowed(admin,manifest,[])
        valid(len(books)==58 and books.keys()==index["volumes"].keys(),"incomplete_shelf")
        request=dict(op="researchDesk",discourse=True,section="continuous",view="sequence",
                     mode="book_review",focus="increments")
        counts=Counter(editions=len(books))
        timings=[]
        def open_page(editions,query="",cursor=None):
            check()
            before=monotonic()
            out=app.serve(admin,dict(request,editions=editions,query=query,cursor=cursor))
            timings.append(round(1000*(monotonic()-before)))
            check()
            decode(out)
            valid(len(out["shelf"])==58 and len(out["blocks"])<=6 and not out["hits"],"wrong_shape")
            valid(set(p["edition"] for b in out["blocks"] for p in b["proofs"])<=set(editions),
                  "outside_selected")
            return out

        current={}
        for ed,slot in index["volumes"].items():
            check()
            current[ed]=set(ui.artifact(slot["handle"])["groups"])
        counts["visible"]=sum(map(len,current.values()))
        for label,n in review.WINDOWS.items():
            prior=ui.artifact(history[n]["heads"][1])["result"]["units"]
            fresh={ed:ids-prior.keys() for ed,ids in current.items()}
            shelf=open_page([],label)
            valid(not shelf["blocks"] and {e["id"] for e in shelf["shelf"] if e["pilot"]}==
                  {ed for ed,ids in fresh.items() if ids},"wrong_editions")
            for e in shelf["shelf"]:
                k=len(fresh[e["id"]])
                valid(e["info"]==(f"新增 {k} 份可核机稿" if k else "未见新增可核稿"),"wrong_total")
            counts["since_"+str(n)]=sum(map(len,fresh.values()))
            if n==1:
                recent=fresh
            del prior
        valid(counts["since_1"]>0,"no_recent_changes")
        unchanged=next(ed for ed,ids in recent.items() if not ids)
        empty=open_page([unchanged])
        valid(not empty["blocks"] and not empty["cursor"],"scope_fallback")
        branch,receipt=ui.compilation(ui.latest())
        valid(branch==state[0],"wrong_receipt")
        changes={ed:ids for ed,ids in recent.items() if ids}
        counts["changed"]=len(changes)
        for ed,ids in changes.items():
            check()
            item=books[ed]
            part=ui.artifact(receipt["books"][ed])
            rows=[]
            view=book_review_desk.reopen(item,status,part,ui.latest()[1]["index"][ed],
                                         current[ed],check,rows)
            expected={digest([review.VERSION,uid]):uid for uid in ids}
            seen=set()
            issues=defaultdict(set)
            clauses=set()
            card_order=[]
            cursor=None
            first_page=None
            context={p["id"]:p for record in rows for p in record["context"]}
            by_draft={entry["unit"]["id"]:r for r in rows for entry in r["entries"]}
            phrase=None
            while True:
                out=open_page([ed],cursor=cursor)
                counts["pages"]+=1
                valid(out["blocks"],"no_progress")
                if first_page is None:
                    first_page=out
                for card in out["blocks"]:
                    card_id=card["id"]
                    valid(card_id in expected and card_id not in seen and card["proofs"],"changed_draft")
                    seen.add(card_id)
                    card_order.append(card_id)
                    uid=expected[card_id]
                    row=by_draft[uid]
                    entry=view.entries[uid]
                    unit=entry["unit"]
                    valid(unit["statement"] in card["text"] and "发言者待核" in card["text"]
                          and not (unit["publication_eligible"] or unit["retrieval_eligible"]
                                   or unit["speaker_verified"]),"changed_authority")
                    exact=set()
                    for p in card["proofs"]:
                        num,a,b=p["page"],p["start"],p["end"]
                        page=view.book.pages[num-1]
                        valid(page.number==num and 0<=a<b<=len(page.text)
                              and page.text[a:b]==p["exact"] and p["url"],"different_original")
                        exact.add((num,a,b))
                        counts["verified_segments"]+=1
                    parents=set()
                    needed=set(unit["revisit"])
                    for use in entry["selected"]:
                        pid=use["ref"]["id"]
                        parent=use["parent"]["id"]
                        parents.add(parent)
                        needed.add(parent)
                        clauses.add(pid)
                        counts["direct_and_other_uses"]+=1
                        valid(all((s["page_number"],s["start"],s["end"]) in exact
                                  for s in use["ref"]["segments"]),"missing_clause")
                        if any(peer!=uid and role!=use["role"] for peer,role in view.citations[pid]):
                            issues["different"].add(card_id)
                        if use["role"] in ("opposes","revises"):
                            issues["response"].add(card_id)
                        if use["role"]=="qualifies":
                            issues["limit"].add(card_id)
                    labels=row["coverage"]
                    for j,c in enumerate(labels):
                        if c["id"] in parents:
                            if c["label"] in ("引述","访谈","注释"):
                                issues["speaker"].add(card_id)
                            if c["label"] in ("异议","自我修正"):
                                issues["response"].add(card_id)
                            if c["label"]=="限定":
                                issues["limit"].add(card_id)
                            continue
                        if c["label"] in ("限定","异议","自我修正") and any(
                                x["id"] in parents for x in labels[max(0,j-1):j+2]):
                            issues["neighbour"].add(card_id)
                            needed.add(c["id"])
                            counts["adjacent"]+=1
                            valid("只供核对" in card["text"],"unmarked_neighbour")
                    if not unit["scope"].strip():
                        issues["blank"].add(card_id)
                    if unit["revisit"]:
                        issues["revisit"].add(card_id)
                    if "同句的范围措辞没有完整落入" in card["text"]:
                        issues["limit"].add(card_id)
                        counts["outside"]+=1
                    for pid in needed:
                        valid(all((s["page_number"],s["start"],s["end"]) in exact
                                  for s in context[pid]["segments"]),"missing_context")
                    if phrase is None:
                        phrase=unit["statement"][:16].strip()
                    actual={tag for name,tag in review.FOCUS.items() if name[1:] in card["kind"]}
                    valid(actual=={k for k in issues if card_id in issues[k]},"different_concerns")
                end=out["cursor"]
                if not end:
                    break
                cursor=[end["ordinal"],ed,end["stamp"]]
            valid(seen==expected.keys(),"lost_draft")
            counts["drafts"]+=len(seen)
            counts["distinct_per_book"]+=len(clauses)
            other=open_page([unchanged,ed])
            valid(other["blocks"]==first_page["blocks"],"two_book_leak")
            valid(phrase and open_page([ed],phrase)["blocks"][0]==first_page["blocks"][0],"phrase")
            for name,tag in review.FOCUS.items():
                check()
                found=open_page([ed],"#近一次 "+name)
                wanted=[k for k in card_order if k in issues[tag]]
                valid([b["id"] for b in found["blocks"]]==wanted[:6]
                      and bool(found["cursor"])==(len(wanted)>6),"filter_mismatch")
                counts[tag]+=len(wanted)
            if cursor:
                for scope,query in (([ed],"#近三次"),([ed,unchanged],"")):
                    try:
                        open_page(scope,query,cursor)
                    except ValueError as exc:
                        valid(str(exc)=="stale_cursor","wrong_rejection")
                        counts["stale_denied"]+=1
                    else:
                        raise ValueError("continued_old_search")
            del view,rows,by_draft,context
        try:
            app.serve(reader,dict(request,query="",editions=[ed]))
        except PermissionError:
            counts["reader_denied"]=1
        else:
            raise ValueError("reader_access")
        try:
            open_page(["00000000-0000-0000-0000-000000000000"])
        except ValueError as exc:
            valid(str(exc)=="unavailable_source","wrong_rejection")
            counts["unavailable_denied"]=1
        else:
            raise ValueError("unavailable_edition")
        valid(ui.sources.heads()==state and ui.recent(ui.BASE/ui.sources.STATUS,6)==history
              and counts["drafts"]==counts["since_1"],"changed_source")
        counts.update(requests=len(timings),median_ms=sorted(timings)[len(timings)//2],maximum_ms=max(timings))
        return dict(counts=dict(counts),work=checkpoint,installed=False,publication=False,approved=None,
                    binary=sha(root.parent/"MacOS/STLOperations"),code=[sha(Path(m.__file__)) for m in modules],
                    test=sha(Path(__file__)))
    packaged("increment-review",exercise)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("checkpoint")
    run(cli.parse_args().checkpoint)

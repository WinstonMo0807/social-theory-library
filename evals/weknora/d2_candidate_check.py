"""Verify an unpublished increment against every current volume and the live notebook.

Never updates ordered-units.status, the paired question panels, or review decisions.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import time_ns

from d2_ordered_units import (BASE, SHELF, STATUS, STAGING, MODEL, desk, fetch, guarded, inventory,
    linked_reading, program, key, safe, shelf, volume, valid, independent, summary, record_candidate, sha)
from d2_ordered_sections import summarize
from d2_continuation_audit import reopen
from d2_voice_scope import freeze


def check_candidate(check,store,stamp):
    from catalog.services.retrieval import ordered_compilation as oc, section_notebook as sn
    from django.contrib.auth import get_user_model
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","database")
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    items,access,current=shelf(check)
    head=desk.last(BASE/STATUS)
    next_head=desk.last(BASE/STAGING)
    valid(next_head["checkpoint"]==stamp and head["checkpoint"]==next_head["parent"], "stale_parent")
    candidate=fetch(store,stamp)
    prior=fetch(store,head["checkpoint"])
    valid(len(items)==58 and candidate["shelf"]==SHELF and candidate["model"]==MODEL and
          candidate["code"]==program(oc) and {k:v for k,v in next_head.items() if k!="at"}==
          record_candidate(head,head,stamp,candidate,lambda k:fetch(store,k)), "receipt")
    source,snapshot,live=linked_reading(oc,store,candidate,check)
    valid({it["edition"] for it in items}==source["index"].keys(),"scope")
    totals,inc=Counter(),Counter()
    kinds,roles,flags=Counter(),Counter(),Counter()
    sections=[]
    def stable():
        current()
        valid(desk.last(BASE/STATUS)==head and desk.last(BASE/STAGING)==next_head, "replaced")
    def load(k,sig):
        answer=store.get(k)
        valid(answer and key(answer)==sig, "changed_answer")
        return answer
    for item in items:
        stable()
        ed=item["edition"]
        queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
        records=[]
        extra=set()
        verified={}
        def reopen_once(proof):
            uid=proof["id"]
            if uid in verified:
                valid(verified[uid]==proof,"replaced_quote")
                return
            check()
            reopen(book,proof,reader,check)
            verified[uid]=proof
            inc.update(reopened=1,cross_page=int(len({s["page_number"] for s in proof["segments"]})>1))
        if ed in candidate["books"]:
            book,plan=volume(item,access,store,check,stable)
            entry=candidate["books"][ed]
            records,view=oc.replay(book,plan,atlas,queue,ledger,entry,load,check)
            valid(all(entry[k]==v for k,v in independent(view,records).items()) and
                  summary(records,view)==entry["counts"] and entry["ledger"]==snapshot["books"][ed],"replay")
            old=prior["books"].get(ed)
            reused=set()
            if old:
                past,previous=oc.replay(book,plan,atlas,queue,ledger,old,load,check)
                valid(all(old[k]==v for k,v in independent(previous,past).items()) and
                      all(view.notes.get(k)==v for k,v in previous.notes.items()),"lost_block")
                reused={r["id"] for r in past}
                # Notebook.notes also contains evidence and relation projections.
                # Count the scholarly proposals separately and retain both invariants.
                ids=[e["unit"]["id"] for r in past for e in r["entries"]]
                valid(len(set(ids))==len(ids) and set(ids)<=previous.notes.keys(),"lost_proposal")
                inc.update(unchanged_notes=len(ids),unchanged_blocks=len(previous.notes))
            for row in records:
                if row["id"] in reused:
                    continue
                extra.add(row["id"])
                for proof in row["context"]:
                    reopen_once(proof)
                inc.update(records=1,lines=len(row["coverage"]),invalid=len(row["holds"]),
                           questions_left=int(bool(row["check"])))
                for entry in row["entries"]:
                    u=entry["unit"]
                    for source_part in entry["selected"]:
                        reopen_once(source_part["ref"])
                    valid(not any(u[k] for k in ("publication_eligible","retrieval_eligible","speaker_verified"))
                          and u["voice"]=="未明" and u["approval"]=="unreviewed", "auto_promoted")
                    inc.update(notes=1,missing_scope=int(not u["scope"].strip()),
                               cautions=int(bool(u["revisit"])))
                    kinds.update([u["kind"]])
                    flags.update(u["review_flags"])
                    roles.update(p["role"] for p in entry["selected"])
        result=summarize(atlas,queue,ledger,records)
        totals.update(result["counts"])
        for run in result["runs"]:
            if not extra.intersection(run["bindings"]):
                continue
            inc.update(changed_sections=1)
            index=run["run"]
            args=(book,plan,atlas,queue,index,records,view,{},check)
            if run["second"] != run["lines"]:
                try:
                    sn.build(*args)
                except ValueError as exc:
                    valid(str(exc)=="reading_gap","bad_failure")
                else:
                    raise ValueError("partial_visible")
                inc.update(partial_stopped=1)
                continue
            page=sn.build(*args)
            details,refs=page
            valid(details["state"]=="machine_draft" and not details["publication_eligible"]
                  and not details["retrieval_eligible"] and details["counts"]["lines"]==run["lines"],"unapproved")
            ids=list(details["blocks"])
            text=sn.markdown(book,page,view,ids) if ids else ""
            if ids:
                valid(text==sn.markdown(book,page,view,list(reversed(ids))) and
                      all(" ^"+view.notes[k] in text for k in ids), "citation_order")
            for ref in refs.values():
                reopen_once(ref)
            for k in (item["rev"], details["sentences"][0]["proof"],details["sentences"][-1]["proof"]):
                check()
                valid(sn.build(*args,withdrawn=[k]) is None, "withdrawal_ignored")
            if ids:
                retired=ids[0]
                left=sn.build(*args,withdrawn=[retired])[0]["blocks"]
                valid(left=={k:v for k,v in details["blocks"].items() if k!=retired},"sibling_changed")
            valid(sn.build(*args)==page, "restore")
            sections.append(dict(stamp=details["id"],run=index,markdown=key(text),counts=details["counts"],
                                 hazards=run["hazards"],open=run["open"]))
            print("checked_section",index,details["counts"],"hazards",run["hazards"],flush=True)
        stable()
    valid(totals["annotated"]==candidate["counts"]["covered"]==prior["counts"]["covered"]+inc["lines"],
          "line_totals")
    valid(totals["proposals"]==candidate["counts"]["proposals"]==inc["notes"]+inc["unchanged_notes"]
          and inc["unchanged_notes"]==prior["counts"]["proposals"],"proposal_totals")
    valid(inc["unchanged_blocks"]==prior["counts"]["wiki"],"block_totals")
    valid(linked_reading(oc,store,candidate,check)==(source,snapshot,live),"changed")
    stable()
    result=dict(current=head["checkpoint"],candidate=stamp,scope=len(items),coverage=dict(totals),
                increment=dict(inc),sections=sections,kinds=dict(kinds),flags=dict(flags),roles=dict(roles),
                code=[sha(Path(m.__file__)) for m in (sn,oc)],status="machine_candidate",promoted=False)
    sig=key(result)
    store.put(sig,result)
    valid(fetch(store,sig)==result,"different_receipt")
    stable()
    log="ordered-units.checked.jsonl"
    if desk.last(BASE/log).get("audit") != sig:
        desk.append(BASE,log,dict(audit=sig,parent=head["checkpoint"],candidate=stamp))
    path=BASE/("candidate-sections-"+str(time_ns())+".json")
    print(path.name,freeze(path,result),dict(inc),dict(totals),dict(roles),flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("stamp")
    args=cli.parse_args()
    safe(lambda:guarded("candidate-check",lambda check,store:check_candidate(check,store,args.stamp)))

"""Compare each proposed statement against every source clause. Keep machine opinions separate."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import time_ns

from d2_ordered_units import (BASE,MODEL,SHELF,STATUS,Reader,desk,fetch,key,safe,guarded,shelf,valid,volume,
                              program,linked_reading,inventory,summary,independent,sha)
from d2_continuation_audit import reopen
from d2_voice_scope import freeze
from d2_ordered_controls import verify as controls

LOG="ordered-review.status.jsonl"


def tally(result,counts,changes):
    counts.update(reviews=1)
    counts.update(["grade_"+result["grade"],"voice_"+result["suggested_voice"]])
    counts.update("flag_"+flag for flag in result["flags"])
    counts.update(scope=int(any(row["scope"] for row in result["rows"])),
                  speaker=int(any(row["speaker"] for row in result["rows"])))
    valid(result["state"]=="machine_recheck" and result["approval"]=="unreviewed" and not any(
          result[k] for k in ("speaker_verified","retrieval_eligible","publication_eligible")),"unsafe")
    for row in result["rows"]:
        counts.update(clauses=1,cross_page=int(len(row["ref"]["segments"])>1))
        changes[(row["previous"] or "unused")+"_"+row["role"]]+=1


class Readback:
    def __init__(self,check):
        from django.contrib.auth import get_user_model
        from catalog.services.retrieval import review_cues
        from d2_review_cues import Pointers
        self.pointers=Pointers(review_cues)
        self.reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
        self.counts=Counter()
        self.checked=set()
        self.check=check

    def original(self,book,ref):
        if ref["id"] not in self.checked:
            reopen(book,ref,self.reader,self.check)
            self.counts.update(positions=1,cross_page=int(len(ref["segments"])>1))
            self.checked.add(ref["id"])

    def verify(self,rv,book,records,bindings,load,view):
        present=rv.reopen(book,records,bindings,MODEL,load,self.check)
        valid(len(present)==len(bindings) and present.keys()<=view.notes.keys(),"lost_review")
        cuts={}
        for record in records:
            self.check()
            self.pointers.inspect(book,record,self.original,present)
            for entry in record["entries"]:
                uid=entry["unit"]["id"]
                if uid not in present:
                    continue
                keys=[record["id"],*bindings[uid],uid]
                keys.extend(record["source"][k] for k in ("initial","initial_response","input","response"))
                if "retry_of" in record["source"]:
                    keys.append(record["source"]["retry_of"])
                for ref in record["context"]:
                    keys.extend([ref["id"],*(s["page_id"] for s in ref["segments"])])
                for k in keys:
                    cuts.setdefault(k,set()).add(uid)
        for unit,review in present.items():
            for clause in review["rows"]:
                self.original(book,clause["parent"])
                self.original(book,clause["ref"])
            for k in [review["id"],review["input"],review["response"],unit,
                      *(row["ref"]["id"] for row in review["rows"])]:
                cuts.setdefault(k,set()).add(unit)
        # Reconstruct once per distinct invalidation set, keeping all independent notes.
        grouped={}
        for k,v in cuts.items():
            expected={uid for uid,r in present.items() if k in r["dependencies"] or k==r["id"]}
            valid(v==expected,"missing_dependency")
            grouped.setdefault(tuple(sorted(expected)),k)
        for expected,k in grouped.items():
            active=rv.reopen(book,records,bindings,MODEL,load,self.check,[k])
            valid(set(active)==set(present)-set(expected),"unrelated_removed")
        valid(not rv.reopen(book,records,bindings,MODEL,load,self.check,[book.source["revision"]])
              and rv.reopen(book,records,bindings,MODEL,load,self.check)==present,"restore")
        self.counts.update(withdrawal_sets=len(grouped),checks=len(cuts),restored=len(present))


def execute(check,store,args):
    from catalog.services.retrieval import ordered_review as rv
    oc=rv.oc
    source_receipt=fetch(store,args.units)
    valid(source_receipt["state"]=="review_only" and source_receipt["model"]==MODEL and
          source_receipt["code"]==program(oc) and source_receipt["shelf"]==SHELF,"wrong_protocol")
    grades=controls(rv,check,store,args.controls)
    source,snapshot,head=linked_reading(oc,store,source_receipt,check)
    items,access,current=shelf(check)
    valid(len(items)==58 and {i["edition"] for i in items}==source["index"].keys(),"shelf")

    def authorize():
        current()
        valid(desk.last(BASE/STATUS)["checkpoint"]==args.units,"expired_proposal")

    def load(handle,stamp):
        raw=store.get(handle)
        valid(raw is not None and key(raw)==stamp,"changed_answer")
        return raw

    authorize()
    old=desk.last(BASE/LOG)
    if args.verify:
        valid(old.get("checkpoint")==args.verify and not args.batches,"no_current_receipt")
    audit=Readback(check) if args.verify else None
    counts,changes,books=Counter(),Counter(),{}
    serial=Reader(check,store,args.batches)
    try:
        for i,item in enumerate(items,1):
            ed=item["edition"]
            if ed not in source_receipt["books"]:
                continue
            authorize()
            receipt=source_receipt["books"][ed]
            queue,atlas,ledger=inventory(oc,store,source,snapshot,item)
            book,plan=volume(item,access,store,check,current)
            records,view=oc.replay(book,plan,atlas,queue,ledger,receipt,load,check)
            before=independent(view,records)
            valid(receipt["graph"]==before["graph"] and receipt["bindings"]==before["bindings"] and
                  receipt["counts"]==summary(records,view) and receipt["ledger"]==snapshot["books"][ed],
                  "wrong_parent")
            bindings={}
            problems={}
            for record in records:
                for entry in record["entries"]:
                    check()
                    u=entry["unit"]
                    uid=u["id"]
                    valid(uid in view.notes and uid not in bindings and uid not in problems,"not_visible")
                    counts.update(proposals=1)
                    req,_,_=rv.prepare(book,record,entry,MODEL)
                    k=key(["review-incomplete",req[0]])
                    failure=store.get(k)
                    if failure is not None:
                        valid(failure==dict(input=req[0],state="incomplete") and store.get(req[0]) is None,
                              "mixed_responses")
                        problems[uid]=k
                        continue
                    try:
                        raw=serial.ask("ordered-review",*req[:4],authorize,req[4])
                    except ValueError as exc:
                        if str(exc)!="incomplete generation":
                            raise
                        authorize()
                        store.put(k,dict(input=req[0],state="incomplete"))
                        problems[uid]=k
                        continue
                    if raw is None:
                        counts.update(pending=1)
                        continue
                    result=rv.bind(book,record,entry,MODEL,raw)
                    tally(result,counts,changes)
                    bindings[uid]=[req[0],key(raw),result["id"]]
            counts.update(held=len(problems))
            books[ed]=dict(snapshot=book.snapshot,graph=receipt["graph"],bindings=bindings,held=problems)
            if audit:
                audit.verify(rv,book,records,bindings,load,view)
            valid(before==independent(view,records),"changed_original")
            authorize()
            print("edition",i,"rechecked",len(bindings),"held",len(problems),flush=True)
    finally:
        serial.finish()
    authorize()
    valid(books.keys()==source_receipt["books"].keys() and
          counts["proposals"]==source_receipt["counts"]["proposals"]==
          counts["reviews"]+counts["pending"]+counts["held"],"lost_proposals")
    report=dict(state="diagnostic_only",version=rv.VERSION,model=MODEL,units=args.units,
                controls=args.controls,control_counts=grades,counts=dict(counts),changes=dict(changes),
                books=books,code=sha(Path(rv.__file__)))
    stamp=key(report)
    authorize()
    valid(linked_reading(oc,store,source_receipt,check)==(source,snapshot,head)
          and desk.last(BASE/LOG)==old,"changed_inputs")
    if args.verify:
        valid(stamp==args.verify and report==fetch(store,args.verify),"changed_review")
        path=BASE/("ordered-review-audit-"+str(time_ns())+".json")
        data=dict(review=stamp,counts=dict(audit.counts),state="diagnostic_only",pointers=audit.pointers.summary())
        valid(data["pointers"]["basis"]["assignments"]==source_receipt["counts"]["use_supports"]
              and data["pointers"]["basis"]["total"]==counts["proposals"],"lost_basis")
        print(path.name,freeze(path,data),data,flush=True)
    elif counts["reviews"]+counts["held"]:
        if old:
            prior=fetch(store,old["checkpoint"])
            valid(prior["units"]==old["units"] and prior["counts"]==old["counts"]
                  and all(prior[k]==report[k] for k in ("version","model","controls","code","state"))
                  and prior["books"].keys()<=books.keys(),"different_review")
            # An appended second pass changes the notebook graph. Reuse only after
            # re-binding the earlier inputs, actual replies and calculated results.
            previous=fetch(store,prior["units"])
            valid(previous["books"].keys()==prior["books"].keys() and
                  all(previous[k]==source_receipt[k] for k in ("shelf","model","code","state")),"wrong_run")
            for ed,p in prior["books"].items():
                before,after=previous["books"][ed],source_receipt["books"][ed]
                valid(p["snapshot"]==before["snapshot"]==after["snapshot"] and
                      p["graph"]==before["graph"] and
                      set(map(tuple,before["bindings"]))<=set(map(tuple,after["bindings"])) and
                      p["bindings"].items()<=books[ed]["bindings"].items() and
                      p["held"].items()<=books[ed]["held"].items(),"lost_answers")
        store.put(stamp,report)
        authorize()
        if stamp!=old.get("checkpoint"):
            desk.append(BASE,LOG,dict(state="diagnostic_only",checkpoint=stamp,units=args.units,counts=dict(counts)))
    print("review",stamp,dict(counts),dict(changes),flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--units",required=True)
    cli.add_argument("--controls",required=True)
    cli.add_argument("--verify")
    cli.add_argument("--batches",type=int,choices=range(25),default=0)
    args=cli.parse_args()
    safe(lambda:guarded("ordered-review",lambda check,store:execute(check,store,args)))

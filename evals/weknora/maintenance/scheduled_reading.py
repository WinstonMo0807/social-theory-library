"""One bounded reading lease, or zero new calls while catching up interrupted projections."""
from argparse import ArgumentParser
from datetime import datetime
import json
from time import monotonic
from unittest.mock import patch

from books import compiled_sources, layout_impact, reading_loop as loop, shelf_session
from contexts import preflight,session
from contexts.batch_guard import BatchGuard
from d2_discourse_plan import BASE,desk,key,valid
from maintenance.stl_schedule import START


class Foreground(session.Probe):
    def read(self):
        status=super().read()
        if status==1 and monotonic()>=getattr(self,"due",0):
            if shelf_session.scheduled_pause() or not preflight.continuity():
                self.reason="foreground"
                return "held"
            self.due=monotonic()+1
        return status


def reception(log,uid,check):
    """Only the last start for the exact one-book program and plan can be reconciled."""
    started=staged=finished=None
    with log.open("rb") as file:
        for i,line in enumerate(file):
            if i%512==0:
                check()
            if uid.encode() not in line:
                continue
            row=json.loads(line)
            if row.get("job")!="shelf-session" or row.get("key")!=uid:
                continue
            if row["status"]=="started":
                started,staged,finished=row,None,None
            elif row["status"]=="staged":
                valid(started and not staged and not finished,"unexpected_stage")
                staged={k:row[k] for k in ("book","root","before","after","calls","first_only",
                                            "first","second","drafts","elapsed_ms")}
            elif row["status"]=="finished":
                valid(started and not finished,"duplicate_finish")
                finished=row["receipt"]
    valid(started and staged,"no_verified_step")
    return started,staged,finished


def bridge(check,store,journal):
    """A source pointer can advance just before a pause interrupts its two derived views."""
    state=journal.state
    fetch=journal.fetch
    plan=fetch(state["plan"])
    live=loop.current_heads()
    if state["stage"]!="reading" or live==loop.heads(plan):
        return None
    batches=state["batches"]
    valid(batches in (0,1) and live[0]!=plan["source"],"unrelated_head")
    intent=dict(version="shelf-session-2",plan=state["plan"],books=1,batches=batches,
                program=shelf_session.programs(),fast=bool(batches),publication=False,academic_acceptance=None)
    uid=key(intent)
    valid(fetch(uid)==intent,"different_program")
    started,step,finished=reception(store.log,uid,check)
    valid(started["plan"]==state["plan"] and started["books"]==1 and started["batches"]==batches,
          "unexpected_session")
    if finished:
        done=loop.validate_completion(fetch,state["plan"],plan,finished,batches)
        valid(done["steps"]==[step] and loop.heads(done)==live,"different_receipt")
        return finished
    target=plan["order"][0]
    old=fetch(plan["source"])
    updated=fetch(live[0])
    ed=fetch(step["before"])["edition"]
    valid(step["book"]==target["book"] and step["root"]==target["root"]
          and old["books"][ed]==step["before"] and updated["books"][ed]==step["after"]
          and 0<=step["calls"]<=4*batches and step["before"]!=step["after"]
          and shelf_session.combine(old,[target],{step["book"]:step["after"]},fetch,check)==updated,
          "unrelated_progress")
    for k,prior in enumerate(loop.heads(plan)[1:],1):
        if live[k]!=prior:
            valid(fetch(live[k])["source"]==live[0],"foreign_projection")
    check()
    valid(loop.current_heads()==live,"changed_source")
    then=monotonic()
    layout_impact.run(check,store,reconcile=True)
    source,knowledge,layout=loop.current_heads()
    valid(source==live[0] and fetch(layout)["knowledge"]==knowledge and fetch(layout)["source"]==source,
          "incomplete_projection")
    # Distinguish restart wall time from uninterrupted throughput. No synthetic model calls.
    duration=round((datetime.now().astimezone()-datetime.fromisoformat(started["at"])).total_seconds()*1000)
    project=round((monotonic()-then)*1000)
    valid(duration>=project,"clock_changed")
    done=dict(session=uid,steps=[step],previews=None,source=source,calls=step["calls"],
              knowledge=knowledge,layout=layout,projections=1,project_ms=project,total_ms=duration,
              reconciled=True,timing="wall_including_pause_and_replay_only_projection",
              disposition="advanced" if step["calls"] else "recovered",
              publication=False,academic_acceptance=None)
    receipt=key(done)
    check()
    store.put(receipt,done)
    loop.validate_completion(fetch,state["plan"],plan,receipt,batches)
    store.event("scheduled-recovery",uid,"reconciled",receipt=receipt)
    return receipt


def process(check,store,mode):
    journal=loop.Journal(store,START)
    valid(mode in ("read","recover") and (mode=="recover" or journal.state["stage"]=="ready"),
          "must_recover_first")
    completion=bridge(check,store,journal) if mode=="recover" else None
    report=loop.drive(check,store,journal,int(mode=="read"),completion=completion)
    check()
    lookup=compiled_sources.synchronize(check,store,report["source"])
    check()
    print("scheduled",report["reason"],report["last"],lookup,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("start",choices=(START,))
    cli.add_argument("mode",choices=("read","recover"))
    args=cli.parse_args()
    preflight.main(args.mode=="read")
    with patch.object(session,"Probe",Foreground),patch.object(session,"TrialGuard",BatchGuard):
        session.safe(lambda:session.protected("scheduled-reading",args.mode=="read",
                                               lambda check,store:process(check,store,args.mode)))

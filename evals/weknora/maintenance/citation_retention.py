"""Measure exact draft citations on a complete frozen set of ranks. No ranking, prompts or grades."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path
import resource
from time import monotonic,sleep
from unittest.mock import patch

from books.verify_annotated_queue import Foreground
from contexts import preflight,session
from contexts.batch_guard import BatchGuard
from d2_discourse_plan import key,sha,valid
from scholar import boundary_reading as br,current_routes
from scholar.edition_trial import locked


def run(check,store,args):
    from django.db import connection
    from catalog.services.research import result_readings as rr,citation_retention as audit
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()==("on",),"wrong_database")
    def code():
        return [sha(Path(s)) for s in (__file__,br.grade.__file__,rr.__file__,audit.__file__,
                                      current_routes.__file__)]
    if args.follow:
        from maintenance import window_followup
        follow_program=window_followup.code()
    before=code()
    start=monotonic()
    prior=args.study==4
    folder=br.fifth.PREVIOUS[-1][0] if prior else br.fifth.ROOT
    trial=br.theory_receipts.PLAN if prior else br.FIVE_PLAN
    exposure=br.FOUR if prior else args.exposure
    valid((prior and not args.exposure) or (not prior and exposure and len(exposure)==64),
          "require_completed_study")
    br.grade.desk.verify_directory(folder)
    old=locked(folder/"exposure.json",exposure)
    valid(old["plan"]==trial and len(set(old["results"]))==len(old["results"])==2,"incomplete")
    with patch.multiple(br.grade,ROOT=folder,EXPOSURE=exposure),patch.object(br.grade.review,"ROOT",folder),\
            patch.object(br.grade.trial,"ROOT",folder):
        report,plan,_,records,traces,counts,_,books,perms,live,watch,_=br.grade.reopen(check,store)
    labels=locked(folder/"hypotheses.json",plan["labels"])
    valid(report==old and len(records)==48 and records.keys()==labels.keys() and len(books)==58,
          "incomplete_records")
    g,user,items,access,view,current,identity,_,_,graph=current_routes.prepare(
        check,store,args.after,with_graph=True)
    valid(items==books and access==perms and (prior or plan["identity"]==key(identity)),"different_scope")
    engine=rr.ResultReadings(user,g,view,graph,watch)
    measure=audit.Retention(engine)
    print("citations",dict(measure.stats),flush=True)
    totals=defaultdict(lambda:defaultdict(Counter))
    group=Counter()
    details={}
    forms={}
    for i,(q,r) in enumerate(records.items(),1):
        check()
        form=("variant" if labels[q]["parent"] is not None else
              "primary" if labels[q]["catalogue_hypotheses"] else "negative")
        group[form]+=1
        valid(set(r["arms"])==set(traces[q])==set(br.ARMS),"missing_arm")
        inputs=key([r,traces[q]])
        marks={}
        values={}
        for arm in br.ARMS:
            watch()
            result,m=measure.trace(dict(refs=r["refs"],final=r["arms"][arm]),traces[q][arm])
            marks[arm]=m
            for stage,data in result.items():
                totals[form][arm+"."+stage].update(data)
            values[arm]=result
        for a,b in (("C","D"),("C","D2"),("D","D2")):
            lost=measure.loss(marks[a]["final"],marks[b]["pool"],marks[b]["final"])
            totals[form][a+"_"+b].update(lost)
            values[a+"_"+b]=lost
        valid(inputs==key([r,traces[q]]),"moved_results")
        details[q]=key([form,inputs,values])
        if args.follow:
            forms[q]=(form,{a:m["initial"] for a,m in marks.items()})
        if i%4==0:
            live()
            current()
            print("confirmed",i,flush=True)
            sleep(.3)
    current()
    live()
    valid(group==dict(primary=38,variant=8,negative=2) and code()==before and
          current_routes.fingerprint(view)==identity["routes"],"changed_scope")
    data=dict(program=before,scope=key(identity),exposure=exposure,counts=counts,groups=dict(group),
              archived_source=plan["source"],source=args.after,retrospective=plan["source"]!=args.after,
              totals={k:{stage:dict(c) for stage,c in rows.items()} for k,rows in totals.items()},
              details=details,citations=dict(measure.stats),ranking_changed=False,models=0,
              publication=False,academic_scores=None)
    if args.follow:
        baseline=store.get(args.follow)
        valid(key(baseline)==args.follow and data==dict(baseline,program=before) and
              baseline["program"][1:]==before[1:],"changed_receipt")
        data["followup"]=window_followup.follow(check,items,graph,records,forms,measure,args.follow)
        current()
        live()
        valid(current_routes.fingerprint(view)==identity["routes"] and before==code()
              and follow_program==window_followup.code(),"changed_followup")
        data["followup"]["program"]=follow_program
        print("follow-up",data["followup"]["stats"],flush=True)
    stamp=key(data)
    store.put(stamp,data)
    valid(store.get(stamp)==data,"lost_receipt")
    print("confirmed study",stamp,data["retrospective"],round(monotonic()-start,2),
          resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//2**20,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("study",type=int,choices=(4,5))
    cli.add_argument("after")
    cli.add_argument("--exposure")
    cli.add_argument("--follow",help="Original verified retention receipt to supplement")
    args=cli.parse_args()
    preflight.main(False)
    with patch.object(session,"Probe",Foreground),patch.object(session,"TrialGuard",BatchGuard):
        session.safe(lambda:session.protected("citation-retention",False,lambda check,store:run(check,store,args)))

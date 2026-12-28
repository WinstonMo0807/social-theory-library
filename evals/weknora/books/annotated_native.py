"""Verify the historical targets of the two annotated worksheets. No native writes.

The default mode only verifies local files and current STL eligibility. A separate
--online <selection> requires the same registered source and a fresh cold admission.
"""
from argparse import ArgumentParser
import json
from pathlib import Path
import resource
import time
from unittest.mock import patch

from books import shelf_step, verify_annotated_queue as trial
from contexts import preflight, session
from contexts.batch_guard import BatchGuard
from d2_discourse_plan import BASE, desk, key, sha, valid
from resource_cycle import inactive


def history(view,kb,pointer,original,check):
    import compiled_sources_desk as source, wiki_review_desk as old, wiki_increment_desk as later
    from catalog.services.research import annotated_queue as aq

    proof=source.artifact(pointer)
    plan=source.artifact(proof["seal"])
    page=view.original.page
    group=page["spec"]["page_metadata"]["projection"]
    count=11 if original else 6
    valid(len(plan["stages"])==count and plan["stages"][-1]==aq.digest(page)
          and plan["target"]==key(kb) and page["spec"]["slug"]=="stl-d2-auto-"+group[:24],
          "wrong_target")
    if original:
        valid(pointer==old.PROOF,"wrong_original")
        old.journal(group,proof["journal"])
    else:
        valid(group==plan["selection"],"wrong_selection")
        later.receipts(plan,proof)
    folders=[BASE/"ordered-native-1"/group]
    if original:
        for sub in ("source-drill","overlap","annotations"):
            folders.append(folders[-1]/sub)
    def read(n,kind):
        check()
        folder=folders[0 if not original or n<=4 else 1 if n<=6 else 2 if n<=10 else 3]
        name=f"v{n}-{kind}.json"
        return json.loads(old.verified(folder/name,proof["journal"][name],4096))
    return aq.VerifiedHistory(kb,page,count,read)


def online(kb,targets,current,check,seal):
    import d2_adopted_draft as adopted
    from d2_bound_service import FOLDER, ROOT, Pilot, active, log, read

    class Viewer(adopted.Native):
        def apply(self,*args,**kwargs):
            raise AssertionError("no_writes")

    # Repeat the original cold check after reconstruction. Do not reset the outer
    # budget for cumulative swap writes.
    current()
    preflight.main(True)
    current()
    desk.verify_directory(FOLDER)
    where=FOLDER/("annotated-readback-"+str(time.time_ns()))
    where.mkdir(mode=0o700)
    log(where,"selected",seal=seal,directory=where.name)
    print("readback",where.name,flush=True)
    size=(ROOT/"usage.jsonl").stat().st_size
    with active(where,check,None,None) as sample:
        current()
        adopted.confinement()
        config=read(ROOT/"kb.json")
        original=read(ROOT/"phase3-20261224/receipt.json")
        valid(config["kb"]==original["kb"]!=kb,"wrong_scope")
        client=Pilot(config,original["bindings"],check)
        try:
            client.login(ROOT/"admin.json",config)
            log(where,"login",normal=True)
            start=adopted.meter(client)
            for page,chain in targets:
                current()
                viewer=Viewer(client,page["spec"]["slug"])
                valid(viewer.kb==kb and sample("readback"),"wrong_service")
                viewer.private()
                chain.compare(page,viewer,current)
                viewer.private()
                valid(viewer.calls==0,"unexpected_writes")
            current()
            valid(adopted.meter(client)==start and sample("final") and
                  (ROOT/"usage.jsonl").stat().st_size==size,"unexpected_activity")
            log(where,"verified",versions=17,writes=0,publication=False)
        finally:
            client.close()
    current()
    valid(inactive(),"still_running")
    log(where,"complete",seal=seal,models=0,versions=17,production=False)
    return where.name


def run(check,store,args):
    from django.contrib.auth import get_user_model
    from django.db import connection
    import compiled_sources_desk as source, wiki_increment_desk as later, wiki_review_desk as old
    import d2_adopted_draft as adopted, d2_bound_service
    from catalog.services.research import annotated_queue as aq
    from catalog.services.retrieval import route_documents, wiki_updates, wiki_delivery

    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","not_readonly")
    started=time.monotonic()
    check()
    def programs():
        return [sha(Path(path)) for path in (__file__,trial.__file__,aq.__file__,old.__file__,
                    later.__file__,shelf_step.__file__,wiki_updates.__file__,wiki_delivery.__file__,
                    adopted.__file__,d2_bound_service.__file__)]
    code=programs()
    state=source.heads()
    valid(state[0]["checkpoint"]==args.after and inactive(),"stale_edition")
    admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    plan,items,statuses,receipt,fresh=shelf_step.prepare(check,store,args)
    kb=adopted.target()
    def current():
        fresh()
        valid(source.heads()==state and desk.last(BASE/later.STATUS)["checkpoint"]==args.proof
              and adopted.target()==kb,"changed_branch")
    def authorized():
        current()
        valid(programs()==code and len(items)==58 and
              set(route_documents.available(source.current_operator(admin)))==set(statuses),
              "changed_authority")
        check()
    authorized()
    sheets=trial.sheets(admin,items,statuses,receipt,args.proof,check,current)
    def verify():
        authorized()
        result=[]
        for (view,_),pointer in zip(sheets,(old.PROOF,args.proof),strict=True):
            view.current()
            prior=history(view,kb,pointer,pointer==old.PROOF,check)
            result.append((view.original.page,prior))
        valid(len({r.read(r.pin.version,"verified")["page"] for _,r in result})==2,"same_page")
        return result
    targets=verify()
    selection=dict(version="annotated-readback-1",code=code,after=args.after,knowledge=plan["knowledge"],
                   layout=plan["layout"],proofs=[old.PROOF,args.proof],
                   targets=[vars(h.pin) for _,h in targets],publication=False)
    seal=key(selection)
    valid([p["version"] for p in selection["targets"]]==[11,6],"wrong_versions")
    where=None
    if args.online is None:
        store.put(seal,selection)
    else:
        valid(args.online==seal and store.get(seal)==selection,"different_selection")
        where=online(kb,targets,authorized,check,seal)
    valid(inactive() and store.get(seal)==selection and
          [vars(h.pin) for _,h in verify()]==selection["targets"],"unsettled")
    authorized()
    print("selection",seal,flush=True)
    report=dict(seal=seal,files=34,versions=[11,6],online=bool(where),directory=where,
                native_writes=0,models=0,academic_acceptance=None,
                elapsed=round(time.monotonic()-started,2),
                rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//2**20)
    stamp=key(report)
    store.put(stamp,report)
    valid(store.get(stamp)==report,"lost_receipt")
    print("checked",stamp,report,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("after")
    cli.add_argument("proof")
    cli.add_argument("--online")
    cli.set_defaults(resume=None)
    args=cli.parse_args()
    preflight.main(args.online is not None)
    with patch.object(session,"TrialGuard",BatchGuard),patch.object(session,"Probe",trial.Foreground):
        session.safe(lambda:session.protected("annotated-readback",False,lambda check,store:run(check,store,args)))

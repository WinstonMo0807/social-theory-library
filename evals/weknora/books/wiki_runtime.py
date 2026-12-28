"""Measure full and scoped Standard on the same private worksheet with no model or draft writes."""
from argparse import ArgumentParser
from collections import Counter
import ctypes
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

from books import worksheet_overlap as stage
from books.shelf_session import scheduled_pause
from d2_bound_service import FOLDER, LIVE, ROOT, Pilot, active, check, desk, log, mac_level, read, sha
from d2_discourse_plan import key
from resource_cycle import host, inactive, wk
from scholar.edition_trial import StrictProbe, session

PLAN = "6a13e0935e6cefa8463f6e32e1d9d06cad022f2094c927f3860e5e75b7a55315"
CHECKED = "9af4d3e535a9c924ddfd6e0365ce678ecbfc773a7c377cfe626871855889e190"


def queue_idle(report):
    check(report["available"] is True and all(report[k] is False for k in
          ("workers_error","queues_error","models_error")), "no_queue_inventory")
    rows = report["queues"]
    check(rows and len({q["name"] for q in rows})==len(rows)
          and any(q["pool"]=="wiki" for q in rows),"missing_queues")
    for q in rows:
        check(all(type(q[k]) is int and q[k]==0 for k in ("pending","active","retry","scheduled"))
              and q["paused"] is False and q["size"] in (q["archived"],q["archived"]+q["completed"]),
              "work_in_queue")
    return dict(queues=len(rows),jobs=0,processed=sum(q["processed"] for q in rows),
                failed=sum(q["failed"] for q in rows),names=key(sorted(q["name"] for q in rows)))


def may_check_queues(body):
    return body.get("success") is True and (body.get("user") or {}).get("is_system_admin") is True


def review_api(guard,sample,kb,pages,journal,live):
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval.wiki_updates import synchronize
    config = read(ROOT/"kb.json")
    original = read(ROOT/"phase3-20261224/receipt.json")
    check(original["kb"]==config["kb"],"wrong_workspace")
    class Viewer(stage.prior.adopted.Native):
        def apply(self,*args):
            raise RuntimeError("read_only")
    class Receipts:
        def read(self,n,kind):
            return journal.read(n,kind)
        def put(self,*args):
            raise RuntimeError("not_acknowledged")
    client = Pilot(config,original["bindings"],guard)
    try:
        # The tenant administrator does not necessarily have the system queue capability.
        # Only keep the role flag. Do not make a denied request or retry with a different identity.
        role=[]
        def role_check(response):
            if response.request.url.path=="/api/v1/auth/login" and response.status_code==200:
                response.read()
                role.append(may_check_queues(response.json()))
        client.session.event_hooks["response"].append(role_check)
        client.login(ROOT/"admin.json",config)
        if role!=[True]:
            print("queue_unavailable system_role_required",flush=True)
            raise PermissionError("system_role_required")
        def snapshot():
            guard()
            r = client.session.get("system/admin/runtime/queues")
            check(r.status_code==200,"queue_query")
            return queue_idle(r.json())
        viewer = Viewer(client,pages[-1]["spec"]["slug"])
        check(viewer.kb==kb,"different_recipient")
        viewer.private()
        before = snapshot()
        sample("before_read")
        start = time.monotonic()
        def fresh():
            live()
            return digest([kb,pages[-1]])
        result = synchronize(pages[-1],Receipts(),viewer,fresh)
        elapsed = round((time.monotonic()-start)*1000)
        check(result=="complete" and viewer.calls==0 and snapshot()==before,"changed_review")
        sample("after_read")
        return dict(before,versions=10,writes=0,elapsed_ms=elapsed)
    finally:
        client.close()


def log_counts(cursor):
    path = ROOT/"logs/api.log"
    check(not path.is_symlink() and path.stat().st_size>=cursor,"log_changed")
    counters=Counter()
    with path.open("rb") as f:
        f.seek(cursor)
        for row in f:
            s=row.lower()
            if b"taskinspector" in s and b"queue info" in s:
                counters["queue_warning"]+=1
            if any(k in s for k in (b"failed",b"refused",b"error",b"unavailable",b"timed out",b"warn")):
                for tag,terms in (("vector",(b"qdrant",b"59444")),("models",(b"59447",)),
                                  ("reader",(b"docreader",b"59448",b"docconverter"))):
                    if any(term in s for term in terms):
                        counters[tag]+=1
    return dict(counters)


def history_runtime(where,guard,validate,task):
    previous={}
    def sample(phase):
        guard()
        metrics=host.sample(previous)
        previous.update(metrics)
        state=wk.snapshot()
        check(metrics["pressure"]=="normal" and (wk.history_ready(state) if phase not in ("A_before","A_after")
              else all(s["state"]=="stopped" for s in state["services"])), "state_mismatch")
        with (where/"resource.jsonl").open("a") as output:
            print(json.dumps(dict(at=time.time(),phase=phase,services=state["services"],
                                  metrics=host.public_metrics(metrics))),file=output)
    def interval(sample_fn,phase):
        for i in range(6):
            if i:
                time.sleep(2)
            sample_fn(phase)
    interval(sample,"A_before")
    with wk.history_only(guard,validate,sample) as watch:
        pid = wk.jobs()["api"]
        buf = ctypes.create_string_buffer(4096)
        n = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(pid,buf,len(buf))
        check(n>0 and Path(buf.value.decode()).samefile(ROOT/"WeKnora"),"running_program")
        interval(watch,"B")
        result=task(watch)
    validate()
    interval(sample,"A_after")
    return result


def perform(guard,store,args):
    sys.path.insert(0,str(LIVE))
    from deploy import new,old,backup,server,config,binary
    def validate():
        guard()
        check(inactive() and wk.ROOT==ROOT and config()==read(LIVE/"confinement.json")
              and binary(server)==new and binary(backup)==old,"changed_installation")
        stage.prior.adopted.confinement()
    validate()
    seal,pages,journal,kb,live=stage.assemble(guard,store,args)
    check(seal==PLAN and stage.prefix(kb,pages,journal)==10 and store.get(CHECKED)["seal"]==seal,
          "not_verified")
    signature=dict(sheet=seal,verified=CHECKED,source=args.after,server=new,settings=key(config()),
                   code=[sha(Path(m)) for m in (__file__,wk.__file__,stage.__file__)])
    full = not args.baseline
    if not full:
        previous=store.get(args.baseline)
        check(key(previous)==args.baseline and previous["signature"]==signature and previous["full"] is True
              and previous["api"]["jobs"]==0 and previous["models"]==0
              and not previous["warnings"].get("queue_warning"),"wrong_baseline")
    desk.verify_directory(FOLDER)
    folder=FOLDER/(("history-full-" if full else "history-scoped-")+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    log(folder,"selected",directory=folder.name,full=full)
    cursor=(ROOT/"logs/api.log").stat().st_size
    usage=(ROOT/"usage.jsonl").stat().st_size
    def normal():
        guard()
        if mac_level()!=1:
            raise InterruptedError("memory_pressure")
    def task(sample):
        normal()
        api=review_api(normal,sample,kb,pages,journal,live)
        log(folder,"api",**api)
        if not full:
            check(all(api[k]==previous["api"][k] for k in ("queues","names","jobs","versions","writes")),
                  "different_scope")
            stage.inspect_vue(folder,read(ROOT/"kb.json"),normal,stage.browser_job(pages))
        live()
        return api
    if scheduled_pause() or stage.prior.cycle.resident(normal):
        raise InterruptedError("foreground")
    validate()
    if full:
        with active(folder,normal,None,None) as sample:
            api=task(sample)
    else:
        api=history_runtime(folder,normal,validate,task)
    validate()
    live()
    check((ROOT/"usage.jsonl").stat().st_size==usage,"model_activity")
    warnings=log_counts(cursor)
    result=dict(signature=signature,full=full,baseline=args.baseline,api=api,models=0,folder=folder.name,
                warnings=warnings,samples=sha(folder/"resource.jsonl"),steps=sha(folder/"steps.jsonl"))
    check(not warnings.get("queue_warning"),"queue_uncertain")
    stamp=key(result)
    store.put(stamp,result)
    check(store.get(stamp)==result,"receipt")
    print("history",stamp,folder.name,"warnings",warnings,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--baseline")
    cli.set_defaults(resume=None)
    args=cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("wiki-history-usage",False,lambda g,s:perform(g,s,args)))

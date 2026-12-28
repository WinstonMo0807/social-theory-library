"""Wait once, in the foreground, for the current sealed research trial to be eligible.

Never reserve a slot, change policy, inspect ranks, or retry a task. exec replaces
the observer with the original entry point including all cold-start checks.
"""
from argparse import ArgumentParser
from collections import Counter
from hashlib import file_digest
import fcntl
import os
from pathlib import Path
import stat
import sys
import time

PLAN,BINDING,COMPANION = (
    "cb5a66146093322da51f2291b040078ad5ecd8d2dc74b55b3cc8e6469a9090c8",
    "c4af069b83546514df7b59489b46512713dbf90762d06f2bae1f455d2415086e",
    "fd23cc62897a0869a542aae16ec0b79b31044a989e1e3468654b93f5aa1ea0f5")
QUERIES = ("0131fa4cb07831ce24ce431be6a782f8f23c049440fe1a196f571a1235820a29",
           "314f1320928fd67d9b7c28f1ca90c9bbf84fa98698b57c1d0ff941f653a5d63a")
COLD = 7680


def fingerprint(path):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_uid!=os.getuid()
                or not 0<st.st_size<512*1024):
            raise ValueError("unsafe_input")
        result=file_digest(f,"sha256").hexdigest()
        current=path.lstat()
        if (not os.path.samestat(current,st) or current.st_size!=st.st_size
                or current.st_mtime_ns!=st.st_mtime_ns or current.st_ctime_ns!=st.st_ctime_ns):
            raise ValueError("input_moved")
        return result


def target(folder,number,first,verify):
    if type(number) is not int or number not in (1,2):
        raise ValueError("unknown_batch")
    for path in (folder,folder/"1",folder/"2"):
        verify(path)
    for path,expected in (("plan.json",PLAN),("bindings.json",BINDING),
                          ("companion.json",COMPANION),("1/queries.json",QUERIES[0]),
                          ("2/queries.json",QUERIES[1])):
        if fingerprint(folder/path)!=expected:
            raise ValueError("different_trial")
    if any(os.path.lexists(folder/k) for k in ("exposure.json","comparison.json",
            "requirements-review.json","2/results.json")):
        raise ValueError("already_completed")
    if number==1:
        if first is not None or os.path.lexists(folder/"1/results.json") or os.path.lexists(folder/"2/seal.json"):
            raise ValueError("wrong_batch")
    elif not first or fingerprint(folder/"1/results.json")!=first:
        raise ValueError("missing_first_batch")
    # Partial work belongs to the original archive, never copy or delete it here.
    return [sys.executable,"-u","-m","scholar.research_inquiry","retrieve",
            PLAN,BINDING,COMPANION,str(number)]


def observe(seconds, probe, schedule, current, *, clock=time.monotonic, sleep=time.sleep):
    if type(seconds) is not int or not 0<=seconds<=900:
        raise ValueError("invalid_wait")
    started=clock()
    counts=Counter()
    low=high=None

    def finish(reason):
        return dict(reason=reason,elapsed=round(clock()-started,2),
                    counts=dict(counts),low=low,high=high)
    while True:
        if probe.read()!=1:
            return finish("protection")
        if type(probe.room) is not int or probe.room<4096:
            return finish("light_floor")
        low=probe.room if low is None else min(low,probe.room)
        high=probe.room if high is None else max(high,probe.room)
        if not current():
            return finish("continuity")
        state=schedule()
        if state not in ("busy","idle"):
            return finish("scheduler")
        if seconds and clock()-started>seconds:
            return finish("timeout")
        if state=="idle" and probe.room>=COLD:
            return finish("candidate")
        counts["busy" if state=="busy" else "headroom"]+=1
        remaining=seconds-(clock()-started)
        if remaining<1:
            return finish("timeout")
        sleep(min(2,remaining))


def main(args):
    from contexts import session,preflight
    import reading_conditions as panel

    base=session.BASE
    session.desk.verify_directory(base)
    folder=base/"scholar-trial-5"
    session.desk.verify_directory(folder)
    runtime=Path(os.environ["NAT"])
    probe=session.Probe()
    def ready():
        return preflight.continuity() and panel.sync_state(runtime,int(time.time()))=="fresh"
    def schedule():
        return panel.broker(waiting=True)
    # Directory serialization is only for simultaneous invocations of this wrapper.
    # It leaves the scheduler, inference lock and shared archive free while waiting.
    fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        os.set_inheritable(fd,True)
        cmd=target(folder,args.number,args.first,session.desk.verify_directory)
        data=observe(args.seconds,probe,schedule,ready)
        if data["reason"]=="candidate":
            if (cmd!=target(folder,args.number,args.first,session.desk.verify_directory)
                    or not os.path.samestat(folder.stat(),os.fstat(fd))
                    or not ready() or schedule()!="idle" or probe.read()!=1 or probe.room<COLD):
                data["reason"]="changed"
        record=dict(batch=args.number,**data,protection=probe.pause_fields(None))
        session.desk.append(base,"trial-window.jsonl",record)
        print("observation",record,flush=True)
        if data["reason"]!="candidate":
            raise SystemExit(42)
        # Successful exec never returns. The child's cold gate, program seal, access,
        # per-query archive checks and every four-question budget are still mandatory.
        os.execv(sys.executable,cmd)
    finally:
        os.close(fd)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("number",type=int,choices=(1,2))
    parser.add_argument("--seconds",type=int,required=True)
    parser.add_argument("--first")
    os.umask(0o077)
    try:
        main(parser.parse_args())
    except (OSError,ValueError):
        print("stopped before handoff",flush=True)
        raise SystemExit(42) from None

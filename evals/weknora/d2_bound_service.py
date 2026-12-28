"""Exclusive, loopback-only Standard experiment. Restore the original program, retain all data."""
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import sys
import time

from d2_console import BASE, ROOT, LIVE, TrialGuard, desk, log, check, mac_level
from d2_voice_cycle import resident
from d2_prefix import safe
from d2_model_probe import Pilot
from d2_unseen import freeze,sha

NAME="STL · 分版原文核验（隔离公开版）"
FOLDER=BASE/"edition-standard-1"


def read(path):
    return json.loads(path.read_bytes())


def members(c):
    c.guard()
    data=c.session.get("tenants/current/members").raise_for_status().json()["data"]
    check(data["total"]==len(data["members"])==1,"workspace_membership")
    m=data["members"][0]
    check(m["username"]=="stl-test-admin" and m["role"] in ("admin","owner") and m["status"]=="active",
          "existing_operator")
    return m["user_id"]


def binding(c,config,name,*,create=False):
    c.guard()
    uid=members(c)
    def all_named():
        response=c.session.get("knowledge-bases").raise_for_status().json()
        check(response["success"] and any(k["id"]==c.kb for k in response["data"]),"original_kb")
        return [k["id"] for k in response["data"] if k["name"]==name]
    matching=all_named()
    if create and not matching:
        c.guard()
        req=dict(name=name,type="document",embedding_model_id=config["embedding"],
                 chunking_config=dict(chunk_size=1024,chunk_overlap=0),
                 indexing_strategy=dict(keyword_enabled=True,vector_enabled=True,wiki_enabled=False,graph_enabled=False))
        response=c.session.post("knowledge-bases",json=req)
        check(response.status_code==201 and response.json()["success"],"kb_create")
        matching=all_named()
        check(matching==[response.json()["data"]["id"]],"created_identity")
    check(len(matching)==1 and matching[0]!=c.kb,"isolated_binding")
    path="knowledge-bases/"+matching[0]
    kb=c.session.get(path).raise_for_status().json()["data"]
    check(kb["name"]==name and kb["id"]==matching[0] and kb["type"]=="document" and
          kb.get("creator_id")==uid and kb["embedding_model_id"]==config["embedding"] and
          not kb.get("summary_model_id") and not (kb.get("question_generation_config") or {}).get("enabled") and
          kb["indexing_strategy"]==dict(keyword_enabled=True,vector_enabled=True,wiki_enabled=False,graph_enabled=False)
          and not kb.get("vector_store_id"),"kb_configuration")
    check(c.session.get(path+"/shares").raise_for_status().json()["data"]["total"]==0,"shared_kb")
    c.guard()
    return dict(kb=matching[0],embedding=config["embedding"],name=name)


@contextmanager
def active(folder,guard,program,pin):
    sys.path.insert(0,str(LIVE))
    from deploy import binary,backup,old,new,server,config,wk,inactive
    from resource_cycle import host
    with wk.exclusive_operation() as run:
        check(wk.ROOT==ROOT and wk.private(ROOT) and wk.private(LIVE) and wk.private(ROOT/"admin.json") and
              inactive() and binary(backup)==old and binary(server)==new and
              config()==read(LIVE/"confinement.json"),"preflight")
        levels=[]
        for _ in range(5):
            guard()
            levels.append(mac_level())
            time.sleep(1)
        log(folder,"headroom",samples=levels)
        if levels.count(1)<2 or not set(levels)<={1,2} or resident(guard):
            raise InterruptedError("pressure or model")
        previous={}
        def sample(phase):
            guard()
            metrics=host.sample(previous)
            previous.update(metrics)
            observation=wk.snapshot()
            with (folder/"resource.jsonl").open("a") as f:
                print(json.dumps(dict(at=time.time(),phase=phase,services=observation["services"],
                                      metrics=host.public_metrics(metrics))),file=f)
            return observation["ready"]
        def interval(phase,ready):
            for i in range(6):
                if i:
                    time.sleep(2)
                check(sample(phase)==ready,"state_changed")
        interval("A_before",False)
        saved=folder/"WeKnora.before"
        started=False
        try:
            if program:
                check(wk.private(program.parent) and binary(program)==pin and inactive(),"candidate")
                os.link(server,saved)
                link=folder/"edition-link"
                os.link(program,link)
                guard()
                check(binary(saved)==new and saved.samefile(server) and inactive(),"current_program")
                os.replace(link,server)
            expected=pin if program else new
            guard()
            check(inactive() and binary(server)==expected and config()==read(LIVE/"confinement.json"),"not_stopped")
            started=True
            run("start",guard)
            for _ in range(40):
                guard()
                if wk.snapshot()["ready"]:
                    break
                time.sleep(1)
            check(sample("ready"),"not_ready")
            pid=wk.jobs()["api"]
            buf=ctypes.create_string_buffer(4096)
            n=ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(pid,buf,len(buf))
            check(n>0 and Path(buf.value.decode()).samefile(server) and sha(server)==expected,"running_program")
            interval("B",True)
            yield sample
        finally:
            if started:
                run("stop")
                for _ in range(30):
                    if inactive():
                        break
                    time.sleep(1)
            check(inactive(),"must_stop")
            if saved.exists() and not saved.samefile(server):
                check(server.samefile(program) and binary(server)==pin and binary(saved)==new,"restore_target")
                back=folder/"return-link"
                os.link(saved,back)
                os.replace(back,server)
            check(binary(server)==new and binary(backup)==old and config()==read(LIVE/"confinement.json"),"restored")
            log(folder,"shutdown",inactive=True,restored=new)
        interval("A_after",False)


def run(stage,operation,program=None,pin=None):
    os.umask(0o077)
    desk.verify_directory(BASE)
    FOLDER.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(FOLDER)
    folder=FOLDER/(stage+"-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print("directory",folder.name,flush=True)
    with TrialGuard(folder,stage) as monitor:
        def guard():
            monitor.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        with active(folder,guard,program,pin) as sample:
            config=read(ROOT/"kb.json")
            original=read(ROOT/"phase3-20261224/receipt.json")
            check(original["kb"]==config["kb"],"prior")
            c=Pilot(config,original["bindings"],guard)
            try:
                c.login(ROOT/"admin.json",config)
                log(folder,"login",normal=True)
                operation(c,config,folder,sample)
            finally:
                c.close()


def prepare(c,config,folder,sample):
    meta=binding(c,config,NAME,create=True)
    path="knowledge-bases/"+meta["kb"]+"/knowledge"
    inventory=c.session.get(path,params={"page":1,"page_size":1}).raise_for_status().json()
    check(inventory["total"]==0 and sample("preparation"),"nonempty")
    stamp=freeze(FOLDER/"binding.json",meta)
    log(folder,"new_inventory",count=0,shared=False,binding=stamp)


if __name__=="__main__":
    safe(lambda:run("prepare",prepare))

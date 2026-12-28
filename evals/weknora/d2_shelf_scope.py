"""Confinement and original admin membership checks for the remaining edition service trial."""
from pathlib import Path
import plistlib
import shutil
from uuid import UUID

from d2_bound_service import ROOT,FOLDER,NAME,check,read,sha,freeze,log,safe,run,binding
from d2_bound_online import PIN,get
from d2_unseen import SHA,shelf
from d2_bound_packets import selected

NAMES={"public":"STL · 全书对照（其余公开版）","registered":"STL · 全书对照（限登录版）"}
FILE=FOLDER/"shelf-binding.json"


def confinement():
    def env(name):
        path=ROOT/"agents"/(name+".plist")
        check(path.is_file() and not path.is_symlink(),"configuration")
        return plistlib.loads(path.read_bytes())["EnvironmentVariables"]
    api=env("api")
    points=env("vector")
    check(api["DISABLE_REGISTRATION"]=="true" and api["SERVER_HOST"]==api["QDRANT_HOST"]==
          points["QDRANT__SERVICE__HOST"]=="127.0.0.1" and api["QDRANT_API_KEY"] and
          api["QDRANT_API_KEY"]==points["QDRANT__SERVICE__API_KEY"],"local_only")
    check(shutil.disk_usage(ROOT).free>=8*1024**3,"disk")


def meter(c):
    m=get(c,c.path)["data"]
    tid=m["tenant_id"]
    check(type(tid) is int and tid>0,"tenant")
    t=get(c,"tenants/"+str(tid))["data"]
    check(t["id"]==tid and t["status"]=="active" and t["storage_used"]>=0,"tenant_status")
    return dict(quota=t["storage_quota"],used=t["storage_used"])


def prepare(c,config,folder,sample):
    from readonly import g
    confinement()
    approved=FOLDER/"public-packets.json"
    check(sha(approved)==PIN and binding(c,config,NAME)==read(approved)["binding"],"public_library")
    met=meter(c)
    log(folder,"meter",**met)
    check(met["quota"]==0 or met["quota"]-met["used"]>=600*1024**2,"space_limit")
    items,statuses,current=shelf(c.guard)
    check(set(NAMES)<=set(statuses) and set(statuses)<=set(NAMES)|{"inherit"} and
          {row["access"] for row in items}==set(NAMES) and not FILE.exists(),"scope")
    first=selected(items)
    targets={}
    for level,name in NAMES.items():
        current()
        part=[v for v in items if v["access"]==level and v!=first]
        count,windows=(10,43080) if level=="public" else (47,106854)
        check(len(part)==count and sum(v["kw"] for v in part)==windows,"prior_counts")
        target=binding(c,config,name,create=True)
        check(str(UUID(target["kb"]))==target["kb"] and target["kb"]!=read(approved)["binding"]["kb"],"separate")
        check(get(c,"knowledge-bases/"+target["kb"]+"/knowledge",page=1,page_size=1)["total"]==0
              and sample("preparation"),"nonempty")
        targets[level]=target
        log(folder,"empty",level=level,books=count,segments=windows,shared=False)
    current()
    check(len({v["kb"] for v in targets.values()})==2 and meter(c)==met,"unexpected")
    log(folder,"bound",digest=freeze(FILE,dict(targets=targets,scope=SHA,pilot=PIN)))


if __name__=="__main__":
    safe(lambda:run("shelf-control",prepare))

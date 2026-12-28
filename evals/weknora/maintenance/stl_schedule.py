"""Launchd wake-up for this one fifth study and its following private 58-edition reading.

The local scheduler owns resource decisions. Only one finite child may run.
No questions, model responses, shell commands or credentials in the scheduler state.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

HOME = Path.home()
ST = HOME/"Documents/ChatGPT/书库维护/source/stl-weknora"
APP = ST/"apps/stl-operations-macos"
NAT = HOME/".local/share/stl/native-lan-20261122"
ROOT = HOME/".local/share/stl/weknora-standard"
BASE = ROOT/"d2-20261225"
BROKER = HOME/".local/share/winston-scheduler"
JOB = BASE/"scheduled-fifth"
TRIAL = BASE/"scholar-trial-5"
START = "e72e2006c705661035d2123fbd85f7fbbb73e99f9077eacadf89808a2a715982"
ANCHOR = "079adc6a209b77ab7479b0fd1c7d624e14dcd9f05e0456cdc6bf502ad668c84a"
DRIVER = "276e153186a97e8d8ff513d6d230c252af9a8277ba23c7c907fa8db1df24178e"
ORDER = ("batch1","batch2","compare","prepare","context","requirements")
PHASES = dict(batch1="第五轮盲测第一批",batch2="第五轮盲测第二批",compare="合并核对两批排名",
              prepare="生成匿名判读材料",context="复核补读原文",requirements="绑定研究问题与证据要求",
              read="58 版自动编纂",recover="按原账本恢复编纂",finished="已处理可自动阅读范围",
              review="需要人工核对")
REASONS = dict(check="部署自检",ready="准备运行",running="运行中",waiting="等待下一次调度",
               pressure="当前内存受保护",room="可用内存不足",busy="调度器忙或模型尚未释放",
               operator="已人工暂停",scheduler="等待本机调度器或站点恢复",sync="等待同步恢复",
               paused="保护暂停，保留断点",disk="等待磁盘余量",cooldown="保护后等待重新采样",
               conflict="程序或回执不一致，未推进",unavailable="暂时无法读取运行条件",
               error="执行异常，保留现场",finished="自动阶段结束，学术审核另计",
               manual="剩余工作需要人工判断",disabled="未启用或已停用")
COLD,LIGHT = 7680,4096


def require(value):
    if not value:
        raise ValueError("invalid_schedule_receipt")


def safe_dir(path):
    s=path.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid==os.getuid() and not s.st_mode&0o077)


def raw(path,limit=8*1024*1024):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        s=os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and not s.st_mode&0o077
                and 0<s.st_size<=limit)
        buf=f.read(limit+1)
        require(len(buf)==s.st_size and os.path.samestat(s,path.lstat()))
        return buf


def hexid(v):
    require(isinstance(v,str) and re.fullmatch("[0-9a-f]{64}",v))
    return v


def digest(data):
    return hashlib.sha256(data).hexdigest()


def artifact(uid):
    record=json.loads(raw(BASE/"artifacts"/(hexid(uid)+".json"),32*1024*1024))
    body=record["body"]
    require(record["key"]==record["digest"]==uid==digest(
        json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()))
    return body


def address(name):
    from compilation_status import last
    return last(BASE/name)


def journal():
    uid=address("reading-loop-"+START+".jsonl")["checkpoint"]
    row=artifact(uid)
    require(row["start"]==START and row["program"]==DRIVER and not row["publication"]
            and row["academic_acceptance"] is None)
    s=row["state"]
    require(type(s["rounds"]) is int and s["rounds"]>=29 and
            s["stage"] in ("ready","reading","control","audit","plan","attention"))
    return uid,s


def edition_counts():
    c=address("book-compilation.status.jsonl")["counts"]
    require(c["lines"]==351208 and 0<=c["second"]<=c["first"]<=c["lines"])
    return {k:c[k] for k in ("lines","first","second","drafts")}


def code_id():
    entries=["maintenance/stl_schedule","maintenance/trial_window","maintenance/scheduled_reading",
             "contexts/preflight","contexts/session","contexts/batch_guard","books/reading_loop",
             "books/shelf_session","books/compiled_sources","books/verify_session","books/reading_round",
             "books/compile_book","books/shelf_step","books/layout_impact","books/pass_audit",
             "scholar/research_inquiry","scholar/boundary_reading","scholar/combined_evidence"]
    files=[ST/("evals/weknora/"+p+".py") for p in entries]
    files += [APP/"reading_conditions.py",APP/"compilation_status.py",ROOT/"readonly.py"]
    return digest("".join(digest(p.read_bytes()) for p in files).encode())


def install_environment():
    paths=[ST/"evals/weknora",ST/"api",ROOT,APP]
    os.environ.update(ST=str(ST),NAT=str(NAT),ROOT=str(ROOT),DEST=str(BASE),
        LAB=str(ROOT),CASE=str(ROOT/"research-tasks-20261224"),LIVE=str(ROOT/"standard-live-20261224"),
        PYTHONPATH=os.pathsep.join(map(str,paths)),PYTHONDONTWRITEBYTECODE="1",
        OMP_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1",MKL_NUM_THREADS="1")
    sys.path[:0]=list(map(str,paths))
    os.chdir(ST)


def atomic(folder,name,data):
    dest=folder/name
    tmp=folder/(name+"."+str(time.time_ns())+".part")
    with tmp.open("xb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.replace(tmp,dest)
    fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def record(state,reason,**extra):
    path=JOB/"status.json"
    last=json.loads(raw(path)) if path.exists() else {}
    now=int(time.time())
    info=dict(at=now,phase=state["phase"],reason=reason,**extra)
    try:
        info.update(edition_counts())
    except (KeyError,OSError,ValueError):
        pass
    phase=PHASES[info["phase"]]
    detail=REASONS[reason]
    text=[time.strftime("%Y-%m-%d %H:%M:%S"),phase+" · "+detail]
    if "room" in info:
        text.append(f'本次余量 {info["room"]} MiB，起步要求 {info["floor"]} MiB')
    text.append(f'盲测已封存 {24*sum(k in state for k in ("first","second"))} / 48 题，人工判读另计')
    if "lines" in info:
        text.append(f'共 {info["lines"]} 句段，初读 {info["first"]}，二读 {info["second"]}，机稿 {info["drafts"]}')
    text.append("本机隔离处理，不发布，不切换生产服务。")
    atomic(JOB,"状态.txt",("\n".join(text)+"\n").encode())
    buf=json.dumps(info,sort_keys=True).encode()
    atomic(JOB,"status.json",buf)
    if (reason in ("running","paused","waiting","error","conflict") or
            (last.get("phase"),last.get("reason"))!=(info["phase"],reason)):
        with os.fdopen(os.open(JOB/"events.jsonl",os.O_APPEND|os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,
                               0o600),"ab") as f:
            f.write(buf+b"\n")


def saved(state):
    atomic(JOB,"progress.json",json.dumps(state,sort_keys=True).encode())


def file_id(name):
    return digest(raw(TRIAL/name))


def validate_shard(number,stamp,trial):
    folder=TRIAL/str(number)
    safe_dir(folder)
    body=raw(folder/"results.json")
    result=json.loads(body)
    seal=raw(folder/"seal.json")
    plan=json.loads(raw(TRIAL/"plan.json"))
    require(digest(body)==stamp and digest(seal)==result["seal"] and
            json.loads(seal)==dict(plan=trial.PLAN,code=plan["code"],binding=trial.BINDING,
                number=number,questions=trial.QUERIES[number-1],identity=plan["identity"]))
    require(len(result["entries"])==24 and result["entries"].keys()==json.loads(raw(folder/"queries.json")).keys())
    for uid,sig in result["entries"].values():
        hexid(uid)
        hexid(sig)


def sealed(state,trial):
    safe_dir(TRIAL)
    for name,want in [("plan.json",trial.PLAN),("bindings.json",trial.BINDING),
                      ("companion.json",trial.COMPANION),("1/queries.json",trial.QUERIES[0]),
                      ("2/queries.json",trial.QUERIES[1])]:
        require(file_id(name)==want)
    keys={"first":"1/results.json","second":"2/results.json","comparison":"comparison.json",
          "exposure":"exposure.json","requirements":"requirements-review.json"}
    if "comparison" in state:
        keys["packet"]="reading-"+hexid(state["comparison"])+".json"
    for field,name in keys.items():
        if field in state:
            require(file_id(name)==hexid(state[field]))


def validate_progress(state):
    phase=state["phase"]
    require(phase in PHASES)
    if phase in ("finished","review"):
        return
    n=ORDER.index(phase) if phase in ORDER else len(ORDER)
    for i,fields in enumerate((("first",),("second",),("comparison","exposure"),
                               ("packet","receipt"),("context",),("requirements",))):
        for field in fields:
            require((field in state)==(i<n))
            if i<n:
                hexid(state[field])
    if n>=2:
        require(state["first"]!=state["second"])


def command(state,trial):
    validate_progress(state)
    phase=state["phase"]
    base=["scholar.research_inquiry"]
    refs=[trial.PLAN,trial.BINDING,trial.COMPANION]
    if phase in ("batch1","batch2"):
        return base+["retrieve",*refs,phase[-1]]
    if phase=="compare":
        return base+["compare",*refs,state["first"],state["second"]]
    if phase=="prepare":
        return base+["prepare",*refs,state["exposure"],state["comparison"]]
    if phase=="context":
        return ["scholar.boundary_reading","--study","5","--exposure",state["exposure"]]
    if phase=="requirements":
        return ["scholar.combined_evidence",state["exposure"]]
    require(phase in ("read","recover"))
    return ["maintenance.scheduled_reading",START,phase]


def study_done(state,output,trial):
    phase=state["phase"]
    n=ORDER.index(phase)
    next_state=dict(state)
    def take(word):
        hits=re.findall(r"^"+word+r" ([0-9a-f]{64})(?: |$)",output,re.M)
        require(len(hits)==1)
        return hits[0]
    if n<2:
        tag=take("results sealed")
        validate_shard(n+1,tag,trial)
        next_state[("first","second")[n]]=tag
    elif phase=="compare":
        a,b=take("comparison"),take("exposure")
        for name,stamp in [("comparison",a),("exposure",b)]:
            doc=raw(TRIAL/(name+".json"))
            data=json.loads(doc)
            require(stamp==digest(doc) and data["plan"]==trial.PLAN and data["binding"]==trial.BINDING
                    and data["results"]==[state["first"],state["second"]] and data["academic_scores"] is None)
        require(len(json.loads(raw(TRIAL/"comparison.json"))["details"])==48)
        next_state.update(exposure=b,comparison=a)
    elif phase=="prepare":
        packet=take("reading-packet")
        receipt,=re.findall(r"^reading-packet [0-9a-f]{64} receipt ([0-9a-f]{64}) ",output,re.M)
        meta=artifact(receipt)
        require(not meta["pilot"] and meta["packet"]==packet and meta["origin"]==state["comparison"]
                and meta["exposure"]==state["exposure"] and meta["academic_scores"] is None
                and meta["publication"] is False)
        next_state.update(packet=packet,receipt=receipt)
    elif phase=="context":
        tag=take("sealed-context")
        row=artifact(tag)
        require(row["academic_scores"] is None and row["publication"] is False and
                row["reranked"] is False and row["extra_model_calls"]==0 and
                all(len(row["groups"][group])==5 and all(x["questions"]==count for x in
                    row["groups"][group].values()) for group,count in (("main",38),("variants",8),("negative",2))))
        next_state["context"]=tag
    else:
        tag=take("requirements")
        require(re.search("^requirements "+tag+" 48 ungraded$",output,re.M))
        data=json.loads(raw(TRIAL/"requirements-review.json"))
        require(len(data["questions"])==48 and data["review"]==
                json.loads(raw(TRIAL/"exposure.json"))["review"])
        next_state["requirements"]=tag
    next_state.update(phase=ORDER[n+1] if n+1<len(ORDER) else "read")
    sealed(next_state,trial)
    validate_progress(next_state)
    return next_state


def reading_state(state):
    uid,s=journal()
    if state["phase"] in ORDER:
        require(uid==ANCHOR and s["rounds"]==29 and s["stage"]=="ready")
        return state
    old=state.get("cursor",ANCHOR)
    # Accept only advance along the existing private journal; never reset to an old plan.
    link=uid
    for _ in range(16):
        if link==old:
            break
        row=artifact(link)
        require(row["program"]==DRIVER and row["start"]==START)
        link=hexid(row["previous"])
    require(link==old)
    stage=s["stage"]
    if stage=="attention":
        return dict(state,phase="review",cursor=uid)
    # After a process exit, reconcile its last reception and regenerate dependent
    # lookups with zero new model calls before issuing another batch.
    recover=stage!="ready" or state.get("inflight") or old!=uid
    return dict(state,phase="recover" if recover else "read",cursor=uid)


def reading_done(state,output):
    m=re.findall(r"^scheduled (batch_limit|inspected|manual_pending|text_exhausted|inspect_stalled_group) "
                 r"([0-9a-f]{64}) ([0-9a-f]{64})$",output,re.M)
    require(len(m)==1)
    reason,uid,lookup=m[0]
    now,s=journal()
    require(now==uid and s["stage"] in ("attention","ready") and
            address("compiled-sources.status.jsonl")["checkpoint"]==lookup)
    plan=artifact(s["plan"])
    require(plan["source"]==address("book-compilation.status.jsonl")["checkpoint"] and
            plan["knowledge"]==address("book-knowledge.status.jsonl")["checkpoint"] and
            plan["counts"]["books"]==58 and not plan["published"] and plan["academic_acceptance"] is None)
    if reason=="text_exhausted":
        require(not plan["order"] and not plan["blocked"] and
                not (plan["counts"]["need_first"]+plan["counts"]["need_second"]))
        phase="finished"
    elif reason in ("manual_pending","inspect_stalled_group"):
        phase="review"
    else:
        require(plan["order"] and s["stage"]=="ready" and
                (state["phase"]=="recover" or state["cursor"]!=uid))
        phase="read"
    return dict(state,cursor=uid,phase=phase,lookup=lookup,rounds=s["rounds"])


def floor(phase):
    return COLD if phase in ("batch1","batch2","read") else LIGHT


def readiness(phase,panel,desk,probe):
    if desk.request(BASE)!="release":
        return "operator"
    if probe.read()!=1:
        return "pressure"
    if probe.room<floor(phase):
        return "room"
    if panel.sync_state(NAT,int(time.time()))!="fresh":
        return "sync"
    status=panel.broker(waiting=True)
    if status!="idle":
        return "busy" if status=="busy" else "scheduler"
    space=os.statvfs(BASE)
    if space.f_bavail*space.f_frsize<4*2**30:
        return "disk"
    return "ready"


def attempt(state,trial,locks):
    phase=state["phase"]
    if phase in ("batch1","batch2"):
        number=int(phase[-1])
        path=TRIAL/str(number)/"results.json"
        if os.path.lexists(path):
            # Requires a previously registered attempt and the complete shard manifest.
            # Native comparison later reopens both sets of individual archive receipts.
            require(state.get("inflight") is True)
            return study_done(state,"results sealed "+file_id(str(number)+"/results.json"),trial)
        trial.target(TRIAL,number,state.get("first"),safe_dir)
    cmd=command(state,trial)
    state.update(inflight=True)
    saved(state)
    record(state,"running")
    # No shell, user arguments, stream files or model text in persistent status.
    process=subprocess.run([sys.executable,"-B","-u","-m",*cmd],cwd=ST,
                           stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                           pass_fds=locks)
    if process.returncode==42:
        raise InterruptedError("guard")
    if process.returncode:
        names=re.findall(rb"\('([A-Za-z_0-9]+\.py)', (\d+)\)",process.stdout)
        state["trace"]=[(f.decode(),int(n)) for f,n in names[-5:]]
        raise RuntimeError("child")
    output=process.stdout.decode("utf-8",errors="replace")
    return study_done(state,output,trial) if phase in ORDER else reading_done(state,output)


def outcome(state,reason,delay):
    if reason=="error":
        state["errors"]=state.get("errors",0)+1
    if reason=="conflict" or state.get("errors",0)>=3:
        state.update(hold=reason)
    state["after"]=int(time.time())+delay
    saved(state)
    record(state,reason)


def wake(state,fd):
    import compilation_status as desk
    import reading_conditions as panel
    from contexts import session
    from maintenance import trial_window as trial

    validate_progress(state)
    if state.get("hold") or state["phase"] in ("finished","review"):
        return
    require(raw(JOB/"enabled").decode().strip()==state["code"])
    if int(time.time())<state.get("after",0):
        return
    phase=state["phase"]
    if phase=="read" and state.get("inflight"):
        phase="recover"
    probe=session.Probe()
    reason=readiness(phase,panel,desk,probe)
    if reason!="ready":
        detail=dict(room=probe.room,floor=floor(phase)) if type(probe.room) is int else {}
        record(state,reason,**detail)
        return
    state=reading_state(state)
    if state["phase"]=="review":
        saved(state)
        record(state,"manual")
        return
    phase=state["phase"]
    sealed(state,trial)
    require(state["code"]==code_id())
    # Recheck before taking the broker's own book fence. The engine lease is held
    # by the existing Mac gateway per request; never hold a second model lease.
    reason=readiness(phase,panel,desk,probe)
    if reason!="ready":
        record(state,reason)
        return
    with (BROKER/"book-session.lock").open("rb") as fence:
        fcntl.flock(fence,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with (BASE/"artifacts/writer.lock").open("rb") as writer:
            fcntl.flock(writer,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with directory_lock(TRIAL) as study:
            updated=attempt(state,trial,(fd,fence.fileno(),study))
    updated.update(inflight=False,after=0,errors=0)
    updated.pop("trace",None)
    saved(updated)
    record(updated,{"finished":"finished","review":"manual"}.get(updated["phase"],"waiting"))


@contextmanager
def directory_lock(folder):
    fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def audit_install(state):
    """No retrieval, inference or reading, even if a large window opens during installation."""
    from contexts import session
    from maintenance import trial_window as trial,scheduled_reading as reader
    import reading_conditions as panel
    import compilation_status as desk
    require(state["code"]==code_id() and reader.loop.fingerprint()==DRIVER)
    reading_state(state)
    sealed(state,trial)
    probe=session.Probe()
    reason=readiness(state["phase"],panel,desk,probe)
    record(state,"disabled",precheck=reason,room=probe.room or 0,floor=floor(state["phase"]))


def tick():
    os.umask(0o077)
    for path in (BASE,JOB,BROKER):
        safe_dir(path)
    with directory_lock(JOB) as fd:
        state=json.loads(raw(JOB/"progress.json"))
        try:
            install_environment()
            if not (JOB/"enabled").exists() or raw(JOB/"enabled")==b"off":
                audit_install(state)
                return
            wake(state,fd)
        except BlockingIOError:
            record(state,"busy")
        except InterruptedError:
            # Native code has already stopped and saved any complete receipts.
            # Re-read from disk so a crash between two stages cannot move the cursor back.
            outcome(json.loads(raw(JOB/"progress.json")),"paused",90)
        except (FileNotFoundError,PermissionError,OSError) as exc:
            record(state,"unavailable",kind=type(exc).__name__,errno=exc.errno)
        except RuntimeError:
            cur=json.loads(raw(JOB/"progress.json"))
            if "trace" in state:
                cur["trace"]=state["trace"]
            outcome(cur,"error",min(3600,300*(2**cur.get("errors",0))))
        except (ValueError,KeyError,IndexError,TypeError,ImportError,AttributeError) as exc:
            import traceback
            cur=json.loads(raw(JOB/"progress.json"))
            cur["trace"]=[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-5:]]
            outcome(cur,"conflict",0)


if __name__=="__main__":
    try:
        tick()
    except BlockingIOError:
        pass

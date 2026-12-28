"""The window is only an observation. The original foreground guard cannot be skipped."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def modules(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for p in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/p))
    import reading_conditions
    from maintenance import trial_window
    return trial_window,reading_conditions


def healthy():
    return dict(protocol=21,time=1000,mode="auto",system=dict(at=999,pressure=1),
                queue=[],active=None,archiveBusy=False,preparing=False,trimPending=False,plans=[],
                registryError=False,storageError=False,archiveUnknown=False,
                apps=dict(at=996,site=True,wx=[True,True]),status=dict(ollama=[],mlx=[],mlxBusy=False))


@pytest.mark.parametrize("key,value,expected",[
    ("preparing",True,"hold"),("mode","library","hold"),("trimPending",True,"hold"),
    ("archiveBusy",True,"hold"),("plans",[{}],"hold"),("protocol",20,"hold"),
    ("time",900,"hold"),("status",{},"hold"),("apps",{},"hold"),("registryError",True,"hold"),
    ("active",{},"busy"),("queue",[{}],"busy"),("status",dict(mlx=["a"],ollama=[],mlxBusy=False),"busy"),
    ("system",dict(at=1000,pressure=2),"hold"),("system",dict(at=1000,pressure=True),"hold")])
def test_only_empty_auto_schedule(modules,key,value,expected):
    w,display=modules
    report=healthy()
    assert display.waiting_status(report,1000)=="idle"
    report[key]=value
    assert display.waiting_status(report,1000)==expected


def watch(modules,rooms,mode="idle",seconds=20,current=True):
    w,_=modules
    elapsed=[0]
    rows=iter(rooms)
    def read():
        probe.room,level=next(rows)
        return level
    probe=SimpleNamespace(read=read)
    return w.observe(seconds,probe,lambda:mode,lambda:current,clock=lambda:elapsed[0],
                     sleep=lambda t:elapsed.__setitem__(0,t+elapsed[0]))


def test_brief_candidate_can_only_offer_a_new_preflight(modules):
    r=watch(modules,[(6205,1),(7070,1),(7679,1),(7680,1)])
    assert r==dict(reason="candidate",elapsed=6,counts=dict(headroom=3),low=6205,high=7680)
    assert watch(modules,[(7800,1)]*3,"busy",4)["reason"]=="timeout"
    assert watch(modules,[(6000,1)],seconds=0)["reason"]=="timeout"
    with pytest.raises(ValueError):
        watch(modules,[],seconds=901)


@pytest.mark.parametrize("room,level,mode,sync,cause",[
    (7800,2,"idle",True,"protection"),(7900,"swap","idle",True,"protection"),
    (4095,1,"idle",True,"light_floor"),(7900,1,"idle",False,"continuity"),
    (8100,1,"hold",True,"scheduler"),(7800,1,None,True,"scheduler")])
def test_no_retry_after_protection(modules,room,level,mode,sync,cause):
    assert watch(modules,[(6500,1),(room,level)],mode,20,sync)["reason"]==cause


@pytest.fixture
def trial(modules,tmp_path,monkeypatch):
    w,_=modules
    for number in ("1","2"):
        (tmp_path/number).mkdir(mode=0o700)
    def stub(name):
        data=name.encode()
        with (tmp_path/name).open("xb") as f:
            f.write(data)
        (tmp_path/name).chmod(0o600)
        return sha256(data).hexdigest()
    for name,attr in (("plan.json","PLAN"),("bindings.json","BINDING"),("companion.json","COMPANION")):
        monkeypatch.setattr(w,attr,stub(name))
    monkeypatch.setattr(w,"QUERIES",tuple(stub(i+"/queries.json") for i in ("1","2")))
    return tmp_path,stub


def test_only_bound_ordered_retrieval(modules,trial):
    w,_=modules
    folder,stub=trial
    def cmd(number,first=None):
        return w.target(folder,number,first,lambda p:None)
    assert cmd(1)[1:5]==["-u","-m","scholar.research_inquiry","retrieve"]
    with pytest.raises(ValueError):
        cmd(2)
    # Original writer owns any interrupted work.
    stub("1/seal.json")
    assert cmd(1)[-1]=="1"
    first=stub("1/results.json")
    with pytest.raises(ValueError):
        cmd(1)
    with pytest.raises(ValueError):
        cmd(2,"0"*64)
    assert cmd(2,first)[-1]=="2"
    stub("2/results.json")
    with pytest.raises(ValueError):
        cmd(2,first)


@pytest.mark.parametrize("what",["plan.json","bindings.json","1/queries.json","companion.json","2/queries.json"])
def test_modified_registration_prevents_handoff(modules,trial,what):
    w,_=modules
    folder,_=trial
    (folder/what).write_bytes(b"different")
    with pytest.raises(ValueError):
        w.target(folder,1,None,lambda p:None)


@pytest.mark.parametrize("switch",["handoff","scheduler","pressure","sync","file_changed","held_lock"])
def test_final_race_and_original_command_only(modules,trial,monkeypatch,tmp_path,switch):
    import fcntl,os,sys
    from contexts import session,preflight
    w,display=modules
    folder,_=trial
    home=tmp_path/"run"
    home.mkdir(mode=0o700)
    real=home/"scholar-trial-5"
    real.mkdir(mode=0o700)
    for name in ("plan.json","bindings.json","companion.json","1","2"):
        (folder/name).rename(real/name)
    monkeypatch.setattr(session,"BASE",home)
    monkeypatch.setenv("NAT",str(home))
    monkeypatch.setattr(display,"sync_state",lambda *a:"fresh")
    replies=iter([True,switch!="sync"])
    monkeypatch.setattr(preflight,"continuity",lambda:next(replies))
    calls=[]
    def status(*,waiting):
        assert waiting
        calls.append(waiting)
        if switch=="file_changed":
            (real/"bindings.json").write_bytes(b"changed")
        return "hold" if switch=="scheduler" and len(calls)>1 else "idle"
    monkeypatch.setattr(display,"broker",status)
    levels=iter([1, 2 if switch=="pressure" else 1])
    probe=SimpleNamespace(room=8064,read=lambda:next(levels),pause_fields=lambda e:{})
    monkeypatch.setattr(session,"Probe",lambda:probe)
    sent=[]
    def handoff(program,command):
        assert program==sys.executable
        sent.append(command)
        raise SystemExit(0)
    monkeypatch.setattr(w.os,"execv",handoff)
    args=SimpleNamespace(seconds=0,number=1,first=None)
    if switch=="held_lock":
        fd=os.open(real,os.O_RDONLY|os.O_DIRECTORY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with pytest.raises(BlockingIOError):
                w.main(args)
        finally:
            os.close(fd)
    elif switch=="file_changed":
        with pytest.raises(ValueError):
            w.main(args)
    else:
        with pytest.raises(SystemExit) as exc:
            w.main(args)
        assert exc.value.code==(0 if switch=="handoff" else 42)
    assert sent==([[sys.executable,"-u","-m","scholar.research_inquiry","retrieve",
                   w.PLAN,w.BINDING,w.COMPANION,"1"]] if switch=="handoff" else [])

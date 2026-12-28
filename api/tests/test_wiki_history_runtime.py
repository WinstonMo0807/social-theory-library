"""Isolated launchctl doubles. Never operate on a real service during these tests."""
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def runtime(monkeypatch,tmp_path):
    root=Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books import wiki_runtime as wr
    wk=wr.wk
    private=tmp_path/"fixtures"
    private.mkdir(mode=0o700)
    agents=private/"agents"
    agents.mkdir(mode=0o700)
    for k in wk.PORTS:
        (agents/(k+".plist")).write_text("")
    running={}
    log=[]
    calls=[]
    def launch(action,domain,path=None):
        tag=Path(path).stem if path else domain.split(".")[-1]
        calls.append((action,tag))
        if action=="bootstrap":
            assert tag not in running
            running[tag]=len(calls)+42
        elif action=="bootout":
            running.pop(tag)
        else:
            raise AssertionError()
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(wk,"ROOT",private)
    monkeypatch.setattr(wk,"launch",launch)
    monkeypatch.setattr(wk,"jobs",lambda:dict(running))
    monkeypatch.setattr(wk,"probe",lambda k:k in running)
    monkeypatch.setattr(wk,"record",log.append)
    monkeypatch.setattr(wk,"time",SimpleNamespace(sleep=lambda _:None,time=lambda:1))
    def report():
        return dict(ready=all(k in running for k in wk.PORTS),
                    services=[dict(name=k,state="ready" if k in running else "stopped") for k in wk.PORTS])
    monkeypatch.setattr(wk,"snapshot",report)
    return wr,wk,log,calls,running


def test_session_is_exclusive_and_never_reports_full_service(runtime):
    _,wk,log,calls,running=runtime
    seen=[]
    with wk.history_only(lambda:None,lambda:None,seen.append) as observe:
        assert list(running)==["pg","redis","api","web"]
        snapshot=wk.snapshot()
        assert not snapshot["ready"] and wk.history_ready(snapshot)
        assert wk.control("status")==dict(snapshot,supervisedHistory=True)
        with pytest.raises(RuntimeError):
            wk.control("stop")
        observe("sample")
    assert seen==["ready","sample","verified"]
    assert not running and not log[-1]["failed"]
    assert calls==[("bootstrap",k) for k in wk.HISTORY_JOBS]+[("bootout",k) for k in reversed(wk.HISTORY_JOBS)]


@pytest.mark.parametrize("kind",["already","pressure","foreign_pid","vector","api","exception","broken"])
def test_abort_never_takes_down_someone_elses_jobs(kind,runtime,monkeypatch):
    _,wk,log,calls,running=runtime
    if kind=="already":
        running["redis"]=7
    if kind=="broken":
        monkeypatch.setattr(wk,"probe",lambda k:k!="api" and k in running)
    def guard():
        if kind=="pressure" and "pg" in running:
            raise InterruptedError()
    with pytest.raises((RuntimeError,InterruptedError)):
        with wk.history_only(guard,lambda:None,lambda phase:None):
            if kind=="api":
                running.pop("api")
            if kind=="foreign_pid":
                running["redis"]=88
            if kind=="vector":
                running["vector"]=777
            if kind=="exception":
                raise RuntimeError("read_error")
    assert running=={"already":{"redis":7},"foreign_pid":{"redis":88},"vector":{"vector":777}}.get(kind,{})
    if kind=="already":
        assert not calls
    else:
        assert log[-1]["phase"]=="shutdown"
        assert bool(log[-1]["failed"])==(kind=="foreign_pid")


def test_unregistered_port_stops_before_start(runtime,monkeypatch):
    _,wk,log,calls,_=runtime
    monkeypatch.setattr(wk,"probe",lambda k:k=="api")
    with pytest.raises(RuntimeError):
        with wk.history_only(lambda:None,lambda:None,lambda p:None):
            pytest.fail()
    assert not calls


@pytest.mark.parametrize("kind",["empty","pending","retry","scheduled","active","paused","failed_check",
                                 "unknown_aggregation","archived","absent","missing_lane","not_bool"])
def test_queue_can_never_fall_back_to_zero(runtime,kind):
    wr,*_=runtime
    job=dict(name="wiki",pool="wiki",pending=0,retry=0,active=0,scheduled=0,archived=0,completed=0,
             processed=2,failed=0,paused=False,size=0)
    data=dict(available=True,queues_error=False,workers_error=False,models_error=False,queues=[job])
    if kind in {"active","pending","scheduled","retry"}:
        job[kind]=1
        job["size"]=1
    if kind=="paused":
        job["paused"]=True
    if kind=="failed_check":
        data["queues_error"]=True
    if kind=="unknown_aggregation":
        job["size"]=1
    if kind=="archived":
        job.update(size=2,archived=2)
    if kind=="absent":
        data["queues"]=[]
    if kind=="missing_lane":
        job["pool"]="other"
    if kind=="not_bool":
        data["available"]=1
    if kind in ("empty","archived"):
        assert wr.queue_idle(data)["jobs"]==0
    else:
        with pytest.raises(RuntimeError):
            wr.queue_idle(data)


def test_no_permission_inference_from_workspace_roles(runtime):
    wr,*_=runtime
    assert not wr.may_check_queues({"success":True,"user":{"role":"owner"}})
    assert not wr.may_check_queues({"success":True,"user":{"is_system_admin":1}})
    assert wr.may_check_queues({"success":True,"user":{"is_system_admin":True}})


def counters():
    base=dict(sizes=[15,51,50,51])
    rows=[dict(open_cases=n,held=k,visible=51-k,cited=direct,context_only=k-direct)
          for n,k,direct in [(1,8,1),(2,12,2),(1,9,1),(0,0,0)]]
    plan=dict(stages=[0]*10,exercise=True,publication=False,counts=rows)
    delivery=dict(verified=dict(first=6,writes=4,repeat_writes=0,versions=10,publication=False))
    vue=dict(checks=[True]*9,draft=True,readerMatch=True,rows=10,automatic=10,manual=0,active=1,
             notice=True,links=127)
    return plan,base,delivery,dict(wikiDraft=dict(response=dict(value=vue)),verified=dict(urls=127))


def test_mac_summary_only_after_verified_restore(runtime):
    import wiki_review_desk as history
    plan,basis,delivery,vue=counters()
    info=history.counters(plan,basis,delivery,vue)
    assert info["shared"]==5 and info["second"]==42 and info["restored"]==51
    assert set(info)=={"versions","links","baseline","first","second","restored","shared","both","direct","context"}


@pytest.mark.parametrize("fault",["partial","release","journal","publication","manual","replay","url","warning"])
def test_mac_rejects_inconsistent_status(runtime,fault):
    import wiki_review_desk as history
    plan,basis,delivery,vue=counters()
    visible=vue["wikiDraft"]["response"]["value"]
    if fault=="partial":
        visible["checks"].pop()
    if fault=="release":
        plan["counts"][-1]["visible"]=52
    if fault=="journal":
        plan["stages"][9]=1
    if fault=="publication":
        plan["publication"]=True
    if fault=="manual":
        visible["manual"]=1
    if fault=="replay":
        delivery["verified"]["repeat_writes"]=1
    if fault=="url":
        visible["links"]=126
    if fault=="warning":
        visible["notice"]=False
    with pytest.raises(ValueError):
        history.counters(plan,basis,delivery,vue)

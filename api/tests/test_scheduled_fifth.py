"""No real scheduler, model requests, questions, library writes or operator decisions here."""
import json
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

import pytest
from maintenance import stl_schedule as s,scheduled_reading as reading

H=[s.digest(str(i).encode()) for i in range(20)]
TRIAL=SimpleNamespace(PLAN=H[0],BINDING=H[1],COMPANION=H[2],QUERIES=H[3:5])


def done(phase):
    fields=["first","second","comparison","exposure","packet","receipt","context","requirements"]
    total=dict(zip(s.ORDER,[0,1,2,4,6,7])).get(phase,8)
    return dict(phase=phase,code=H[-1],**dict(zip(fields[:total],H[5:])))


@pytest.mark.parametrize("phase",s.ORDER+("read","recover"))
def test_next_stage_only_with_correct_previous_receipts(phase):
    state=done(phase)
    args=s.command(state,TRIAL)
    if phase=="read" or phase=="recover":
        assert args==["maintenance.scheduled_reading",s.START,phase]
    elif phase in ("batch1","batch2"):
        assert args==["scholar.research_inquiry","retrieve",*H[:3],phase[-1]]
    elif phase=="compare":
        assert args[-2:]==H[5:7]
    elif phase=="prepare":
        assert args[-2:]==[H[8],H[7]]
    else:
        assert args[-1]==H[8] and "--links" not in args
    if phase!="batch1":
        del state["first"]
        with pytest.raises(ValueError):
            s.command(state,TRIAL)


@pytest.mark.parametrize("mode,room,level,action,service,want",[
    ("idle",7679,1,"release","fresh","room"),("idle",7680,1,"release","fresh","ready"),
    ("idle",8660,2,"release","fresh","pressure"),("hold",9000,1,"release","fresh","scheduler"),
    ("busy",8192,1,"release","fresh","busy"),("idle",8192,1,"manual","fresh","operator"),
    ("idle",8192,1,"release","stale","sync")])
def test_pressure_and_operator(mode,room,level,action,service,want,monkeypatch,tmp_path):
    monkeypatch.setattr(s,"BASE",tmp_path)
    panel=SimpleNamespace(broker=lambda waiting:mode,sync_state=lambda *a:service)
    desk=SimpleNamespace(request=lambda base:action)
    probe=SimpleNamespace(room=room,read=lambda:level)
    assert s.readiness("batch2",panel,desk,probe)==want


def test_guard_then_resume_without_duplicate_first(monkeypatch,tmp_path):
    state=done("batch2")
    monkeypatch.setattr(s,"TRIAL",tmp_path)
    child=SimpleNamespace(returncode=42,stdout=b"")
    trial=SimpleNamespace(**vars(TRIAL),target=lambda *a:None)
    with patch.object(s,"saved") as save,patch.object(s,"record"),patch.object(
            s.subprocess,"run",return_value=child) as launch:
        with pytest.raises(InterruptedError):
            s.attempt(state,trial,())
        assert launch.call_args.args[0][-1]=="2" and save.called
        assert state["inflight"] and state["first"]==H[5] and "second" not in state
        (tmp_path/"2").mkdir()
        (tmp_path/"2/results.json").write_text("complete")
        with patch.object(s,"file_id",return_value=H[6]),patch.object(s,"validate_shard") as verify,\
                patch.object(s,"sealed"):
            after=s.attempt(state,trial,())
            assert after["phase"]=="compare" and after["second"]==H[6]
            verify.assert_called_once_with(2,H[6],trial)
            assert launch.call_count==1


@pytest.mark.parametrize("n",[23,24,25])
def test_exact_question_manifest(n,tmp_path,monkeypatch):
    monkeypatch.setattr(s,"TRIAL",tmp_path)
    folder=tmp_path/"1"
    folder.mkdir(mode=0o700)
    def write(path,data):
        s.atomic(path.parent,path.name,json.dumps(data).encode())
        return s.digest(path.read_bytes())
    q={str(i):"opaque" for i in range(24)}
    write(folder/"queries.json",q)
    write(tmp_path/"plan.json",dict(code=H[9],identity=H[10]))
    seal=write(folder/"seal.json",dict(plan=H[0],binding=H[1],code=H[9],identity=H[10],
                                        number=1,questions=H[3]))
    stamp=write(folder/"results.json",dict(seal=seal,entries={str(i):H[7:9] for i in range(n)}))
    if n==24:
        s.validate_shard(1,stamp,TRIAL)
        with pytest.raises(ValueError):
            s.validate_shard(1,H[-1],TRIAL)
    else:
        with pytest.raises(ValueError):
            s.validate_shard(1,stamp,TRIAL)


def test_invalid_answer_or_claimed_grade_cannot_release_reader():
    state=done("requirements")
    with pytest.raises(ValueError):
        s.study_done(state,"requirements "+H[9]+" 47 ungraded",TRIAL)
    with pytest.raises(ValueError):
        s.study_done(state,"requirements "+H[9]+" 48 graded",TRIAL)
    with patch.object(s,"artifact",return_value={"academic_scores":{"positive":5}}),pytest.raises(ValueError):
        s.study_done(done("context"),"sealed-context "+H[11],TRIAL)


def test_existing_manual_pause_never_cleared():
    with patch.object(s,"journal",return_value=(s.ANCHOR,dict(stage="attention",rounds=29))):
        assert s.reading_state(done("read"))["phase"]=="review"


@pytest.mark.parametrize("stage",("reading","plan","control","audit"))
def test_reading_always_reconciles_an_interrupted_boundary(stage):
    state=done("read")
    with patch.object(s,"journal",return_value=(s.ANCHOR,dict(stage=stage,rounds=29))):
        assert s.reading_state(state)["phase"]=="recover"


def test_advance_rejected_before_quiz_or_on_detached_chain():
    with patch.object(s,"journal",return_value=(H[1],dict(stage="ready",rounds=30))):
        with pytest.raises(ValueError):
            s.reading_state(done("batch1"))
        with patch.object(s,"artifact",return_value=dict(start=s.START,program=s.DRIVER,previous=H[2])):
            with pytest.raises(ValueError):
                s.reading_state(done("read"))


def test_nonblocking_same_job_and_fence(tmp_path):
    with s.directory_lock(tmp_path),pytest.raises(BlockingIOError):
        with s.directory_lock(tmp_path):
            pytest.fail("acquired duplicate")


def test_replay_or_one_batch(tmp_path):
    for mode in ("read","recover"):
        with patch.object(reading.loop,"Journal",return_value=SimpleNamespace(state={"stage":"ready"})),\
                patch.object(reading.loop,"drive",return_value=dict(source=H[1],reason="inspected",last=H[2])) as call,\
                patch.object(reading.compiled_sources,"synchronize",return_value=H[3]),\
                patch.object(reading,"bridge",return_value=None) as recovery:
            reading.process(lambda:None,None,mode)
            assert call.call_args.args[3]==int(mode=="read")
            assert recovery.called==(mode=="recover")


def test_wake_after_pressure_and_interrupted_launch(tmp_path,monkeypatch):
    """Exercise actual locks, pause deadline and on-disk handoff with a stubbed child."""
    from maintenance import trial_window
    monkeypatch.syspath_prepend(str(s.APP))
    for name in ("BASE","JOB","TRIAL","BROKER"):
        path=tmp_path/name
        path.mkdir(mode=0o700)
        monkeypatch.setattr(s,name,path)
    (s.BASE/"artifacts").mkdir()
    (s.BASE/"artifacts/writer.lock").touch()
    (s.BROKER/"book-session.lock").touch()
    monkeypatch.setattr(s,"install_environment",lambda:None)
    monkeypatch.setattr(s,"edition_counts",lambda:{})
    monkeypatch.setattr(s,"code_id",lambda:H[-1])
    monkeypatch.setattr(s,"journal",lambda:(s.ANCHOR,dict(stage="ready",rounds=29)))
    monkeypatch.setattr(s,"sealed",lambda *a:None)
    monkeypatch.setattr(trial_window,"target",lambda *a:None)
    monkeypatch.setattr(s,"validate_shard",lambda *a:None)
    timer=SimpleNamespace(at=1000,reason="pressure")
    monkeypatch.setattr(s,"time",SimpleNamespace(time=lambda:timer.at,time_ns=s.time.time_ns,
                                                 strftime=s.time.strftime))
    monkeypatch.setattr(s,"readiness",lambda *a:timer.reason)
    children=[]
    def run(cmd,**kwargs):
        assert len(kwargs["pass_fds"])==3
        children.append(cmd[-1])
        return SimpleNamespace(returncode=42 if len(children)==1 else 0,
                               stdout=("results sealed "+H[5]+"\n").encode())
    monkeypatch.setattr(s.subprocess,"run",run)
    prior=s.os.umask(0o077)
    try:
        s.atomic(s.JOB,"enabled",H[-1].encode())
        s.saved(done("batch1"))
        def wake():
            s.tick()
            return json.loads(s.raw(s.JOB/"progress.json"))
        assert wake()==done("batch1") and not children
        timer.reason="ready"
        interrupted=wake()
        assert interrupted["inflight"] and interrupted["after"]==1090
        timer.at+=60
        assert wake()==interrupted and children==["1"]
        timer.at+=60
        current=wake()
        assert current["phase"]=="batch2" and current["first"]==H[5] and not current["inflight"]
        assert children==["1","1"]
        assert [json.loads(x)["reason"] for x in s.raw(s.JOB/"events.jsonl").splitlines()]==[
            "pressure","running","paused","running","waiting"]
    finally:
        s.os.umask(prior)

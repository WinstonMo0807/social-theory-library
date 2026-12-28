"""Read-only cost diagnostics must not confuse a recovery with free generation."""
from pathlib import Path
import json

import pytest


@pytest.fixture
def meter(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from maintenance import reading_costs
    return reading_costs


@pytest.fixture
def sample():
    def event(t, job, status, uid, **kwargs):
        return t,dict(job=job,status=status,key=uid,**kwargs)
    jobs=[
        event(1,"shelf-session","started","first",plan="plan"),
        event(2,"ordered-units","started","req"),
        event(3,"shelf-session","ready","first",stage="before_stream",cold=True),
        event(4,"ordered-units","saved","req"),
        event(4,"chapter-budget","sample","point",stage="saved",swap=999,memory=200,pressure="normal"),
        event(5,"ordered-units","started","again"),
        event(6,"shelf-session","paused","first",stage="before_stream"),
        event(6,"ordered-units","paused","again"),
        event(7,"shelf-session","started","resume",plan="plan"),
        event(9,"shelf-session","finished","resume",receipt="finished")]
    models=[dict(at=4.3,model="local",ms=1000,prompt=300,generated=100,complete=True,stop="stop")]
    window=dict(first=0,end=13,control_at=9,plan="plan",session="resume",completion="finished",
                calls=0,attempts=2,disposition="recovered",kind="second",progress=2,initial=0,reread=2,drafts=1,
                edition=46,total_ms=1900,project_ms=500,verify_ms=100)
    return [window],jobs,models,"local",lambda:None


def test_recovery_counts_pre_pause_work_and_preflight_without_call(meter,sample):
    data=meter.summarize(*sample)
    counts=data["counts"]
    assert counts["prior_calls"]==counts["requests"]==counts["cold"]==counts["not_sent"]==1
    assert counts["model_ms"]==1000 and counts["in_final"]==0 and counts["prompt"]==300
    assert data["phases"]["second"]["peak"]==200 and data["span_s"]==13
    assert "req\"" not in json.dumps(data) and "local" not in json.dumps(data)


def test_length_consumes_tokens_even_when_no_answer(meter,sample):
    sample[1][3][1]["status"]="failed"
    sample[2][0].update(complete=False,stop="length")
    result=meter.summarize(*sample)["counts"]
    assert result["clipped"]==1 and result["clipped_ms"]==1000 and result["clipped_tokens"]==400


@pytest.mark.parametrize("case",["actor","extra","outside","missing","job","partial","time","mismatch",
                                 "pause","other","stock","swapped","session","missing_sample","kind",
                                 "wrong_attempts","wrong_count","wrong_plan","invalid_duration"])
def test_reject_ambiguous_or_missing_charge(meter,sample,case):
    windows,jobs,models,_,_=sample
    if case=="actor": models[0]["model"]="someone_else"
    if case=="extra": models.append(dict(models[0]))
    if case=="outside": models.append(dict(models[0],at=11))
    if case=="missing": models.clear()
    if case=="job": jobs[3][1]["key"]="other"
    if case=="partial": jobs.pop(3)
    if case=="time": models[0]["at"]=6
    if case=="mismatch": models[0]["complete"]=False
    if case=="pause": jobs[7][1]["status"]="saved"
    if case=="other": jobs[2][1]["key"]="someone_else"
    if case=="stock": jobs[4][1]["swap"]=True
    if case=="swapped": jobs[3],jobs[2]=jobs[2],jobs[3]
    if case=="session": jobs[-1][1]["receipt"]="other"
    if case=="missing_sample": jobs.pop(4)
    if case=="kind": jobs[3][1]["job"]="ordered-role"
    if case=="wrong_attempts": windows[0]["attempts"]=3
    if case=="wrong_count": windows[0]["calls"]=1
    if case=="wrong_plan": windows[0]["plan"]="other"
    if case=="invalid_duration": models[0]["ms"]=False
    with pytest.raises(ValueError):
        meter.summarize(*sample)


@pytest.mark.parametrize("case",["ok","partial","mode","symlink","directory"])
def test_log_is_private_and_complete(meter,tmp_path,case):
    tmp_path.chmod(0o700)
    file=tmp_path/"test"
    file.write_bytes(b'{"test":1}'+(b"" if case=="partial" else b"\n"))
    file.chmod(0o600 if case!="mode" else 0o644)
    if case=="symlink":
        file.symlink_to(file.rename(tmp_path/"other"))
    if case=="directory":
        file=tmp_path/"directory"
        file.mkdir()
    seen=[]
    if case=="ok":
        meter.scan(file,lambda:None,seen.append)
        assert seen==[{"test":1}]
    else:
        with pytest.raises((OSError,ValueError)):
            meter.scan(file,lambda:None,seen.append)
        assert not seen


def test_save_can_cross_second_but_model_time_must_fit(meter,sample):
    sample[1][3]=(5,sample[1][3][1])
    assert meter.summarize(*sample)["counts"]["requests"]==1
    sample[1][3]=(6,sample[1][3][1])
    with pytest.raises(ValueError,match="mismatched_inference"):
        meter.summarize(*sample)


def test_first_and_second_in_one_round_are_not_charged_to_same_stage(meter,sample):
    windows,jobs,models,_,_=sample
    windows[0].update(kind="mixed",initial=2,progress=4,control_at=17,end=18,calls=1,
                      disposition="advanced")
    for i in (1,3):
        jobs[i][1]["job"]="ordered-role"
    jobs[-1:]=[
        (9,dict(job="ordered-units",key="later",status="started")),
        (10,dict(job="shelf-session",key="resume",status="ready",stage="before_stream",cold=False)),
        (11,dict(job="ordered-units",key="later",status="saved")),
        (12,dict(jobs[4][1])),(17,jobs[-1][1])]
    models.append(dict(models[0],at=11.5,ms=1200))
    stats=meter.summarize(*sample)
    phase=stats["phases"]["mixed"]["counts"]
    assert phase["first_ms"]==1000 and phase["second_ms"]==1200
    assert phase["in_final"]==phase["prior_calls"]==phase["cold"]==1
    assert phase["model_ms"]==2200
    for i in (1,3):
        jobs[i][1]["job"]="ordered-units"
    with pytest.raises(ValueError,match="mixed_order"):
        meter.summarize(*sample)

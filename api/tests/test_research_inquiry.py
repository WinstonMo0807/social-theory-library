"""No production data or private prompts, no running model."""
from pathlib import Path
from types import SimpleNamespace
import pytest


@pytest.fixture
def inquiry(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import research_inquiry
    return research_inquiry


def test_fifth_setup_keeps_previous_studies_separate(inquiry,monkeypatch):
    f=inquiry
    p=f.prior
    q=p.paired
    old=(p.VERSION,p.ROOT,p.RULE,p.PREVIOUS,p.INPUTS,p.BatchGuard,p.pin,q.pin,q.trial.pin,q.ROOT)
    monkeypatch.setattr(q.trial.first,"pin",lambda check:"existing")
    with pytest.raises(InterruptedError), f.experiment(), p.study():
        assert p.VERSION==q.RULE["version"]=="scholar-5"
        assert q.RULE["excluded"]==663 and len(p.PREVIOUS)==4
        assert p.ROOT==q.review.ROOT==q.trial.ROOT==q.ROOT==f.ROOT
        assert f.ROOT not in {folder for folder,_ in p.PREVIOUS}
        assert q.session.TrialGuard is f.StudyGuard
        assert q.session.Probe is q.trial.StrictProbe
        assert q.INPUTS.keys()=={"prompts.tsv","parallels.tsv"}
        assert q.trial.pin(lambda:None)==q.pin(lambda:None)==f.pin(lambda:None)
        raise InterruptedError
    assert (p.VERSION,p.ROOT,p.RULE,p.PREVIOUS,p.INPUTS,p.BatchGuard,p.pin,q.pin,q.trial.pin,q.ROOT)==old


def fake_input():
    return [f"{n}\tfirst {n}\tsecond {n}" for n in range(1,41)]


@pytest.mark.parametrize("bad",["1\ta\tb","1\titem\titem","2\tfirst\tsecond",
                                "1\tone\ttwo\tthree","1\t \tcomplete","1\tone"])
def test_require_two_distinct_parts_in_order(inquiry,bad):
    rows=fake_input()
    assert inquiry.criteria("\n".join(rows))[40]==["first 40","second 40"]
    with pytest.raises(ValueError):
        inquiry.criteria("\n".join([bad]+rows[1:]))
    with pytest.raises(ValueError):
        inquiry.criteria("\n".join(rows[:39]))


def test_requirements_are_not_loaded_in_ranker(inquiry,monkeypatch):
    calls=[]
    monkeypatch.setattr(inquiry,"checked_criteria",lambda:calls.append("read"))
    monkeypatch.setattr(inquiry,"original_run",lambda args:calls.append(args.mode))
    monkeypatch.setattr(inquiry.preflight,"main",lambda heavy:calls.append(heavy))
    for m in ["seal","bind","qualify","retrieve"]:
        inquiry.run(SimpleNamespace(mode=m))
    assert calls==["read",False,"seal",False,"bind",False,"qualify",True,"retrieve"]


def test_existing_protection_always_runs(inquiry):
    clock=[0]
    events=[]
    latched=SimpleNamespace()
    levels=iter([1,1,"warning",1])
    poll=inquiry.gate(lambda:next(levels),latched,lambda:events.append("read"),
                      lambda:clock[0]<1,lambda:clock[0])
    assert poll()==1 and poll()==1 and events==["read"]
    assert poll()=="warning"
    clock[0]=1
    assert poll()=="paused" and latched.cause=="continuity"


@pytest.mark.parametrize("reason",["scheduler_paused","foreground_health_pending","site_health_pending"])
def test_deferral_preserves_reason(inquiry,reason):
    p=SimpleNamespace()
    poll=inquiry.gate(lambda:1,p,lambda:reason,lambda:pytest.fail("ignored hold"))
    assert poll()=="paused" and p.cause==reason


def test_unknown_health_stops(inquiry):
    def failure():
        raise OSError("data must not be retained")
    p=SimpleNamespace()
    assert inquiry.gate(lambda:1,p,lambda:None,failure)()=="paused"
    assert vars(p)==dict(reason="idle_or_budget",cause="unavailable")


def test_exact_input_required(inquiry,monkeypatch,tmp_path):
    from hashlib import sha256
    raw="\n".join(fake_input()).encode()
    monkeypatch.setattr(inquiry,"SOURCE",tmp_path)
    monkeypatch.setattr(inquiry,"REQUIREMENTS",sha256(raw).hexdigest())
    p=tmp_path/"obligations.tsv"
    with p.open("xb") as file:
        file.write(raw)
    assert len(inquiry.checked_criteria())==40
    with p.open("ab") as file:
        file.write(b"\n")
    with pytest.raises(ValueError,match="changed_requirements"):
        inquiry.checked_criteria()

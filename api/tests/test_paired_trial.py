from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def runner(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import paired_trial
    return paired_trial


def test_no_replacement_of_study_two_even_on_failure(runner,tmp_path,monkeypatch):
    old = runner.trial.ROOT,runner.trial.RULE,runner.trial.pin,runner.review.ROOT
    monkeypatch.setattr(runner,"ROOT",tmp_path)
    with pytest.raises(InterruptedError),runner.study():
        assert runner.trial.ROOT==runner.review.ROOT==tmp_path
        assert runner.trial.pin is runner.pin and runner.trial.RULE["version"]=="scholar-3"
        assert runner.PREVIOUS==old[0] and runner.PREVIOUS!=tmp_path
        raise InterruptedError()
    assert old==(runner.trial.ROOT,runner.trial.RULE,runner.trial.pin,runner.review.ROOT)


def test_changed_private_prompt_rejected_before_sealing(runner,tmp_path,monkeypatch):
    from hashlib import sha256
    monkeypatch.setattr(runner,"SOURCE",tmp_path)
    monkeypatch.setattr(runner,"INPUTS",{"a":sha256(b"ok").hexdigest()})
    monkeypatch.setattr(runner.desk,"verify_directory",lambda path:None)
    target = tmp_path/"a"
    import os
    with os.fdopen(os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"wb") as f:
        f.write(b"ok")
    assert list(runner.read_inputs())==["ok"]
    target.write_bytes(b"else")
    with pytest.raises(ValueError,match="changed_input"):
        list(runner.read_inputs())


@pytest.mark.parametrize("fault",["plan","binding","identity","missing","extra","malformed"])
def test_all_48_proofs_must_belong_to_same_binding(runner,monkeypatch,fault):
    expected = {str(k):runner.key([k]) for k in range(48)}
    monkeypatch.setattr(runner.trial,"open_plan",lambda *a:({"identity":"now"},[]))
    monkeypatch.setattr(runner.trial,"attest",lambda *a:expected)
    saved = dict(plan="plan",binding="bind",identity="now",proofs=expected.copy())
    monkeypatch.setattr(runner,"locked",lambda *a:saved)
    def read():
        return runner.paired(None,"plan","bind","stamp")
    assert read()[-1]==expected
    if fault=="missing":
        del saved["proofs"]["8"]
    elif fault=="extra":
        saved["proofs"]["extra"]=runner.key([])
    elif fault=="malformed":
        saved["proofs"]["12"]="z"*64
    else:
        saved[fault]="prior"
    with pytest.raises(ValueError,match="wrong_companion"):
        read()


def test_reordered_nomination_or_link_cannot_seed_companion(runner,monkeypatch):
    @dataclass
    class Offer:
        excerpt: str
        via: str
        link: str | None
    offers = [Offer("a","a",None),Offer("b","a","compare"),Offer("c","c",None)]
    view = SimpleNamespace(suggest=lambda *a,**kw:offers,generation="current",scope={"book":1})
    seeds = ["a","c"]
    monkeypatch.setattr(runner.companion_reading,"inspect",lambda *a:None)
    engine = SimpleNamespace(resolve=lambda hits:{},companion=lambda *a:dict(suggested=seeds))
    def check(order):
        return runner.qualify_question(view,None,engine,"question",runner.key([vars(o) for o in order]))
    assert check(offers)["suggested"]==["a","c"]
    with pytest.raises(ValueError,match="different_offers"):
        check(offers[::-1])
    seeds[:] = ["b"]
    with pytest.raises(ValueError,match="wrong_seed_order"):
        check(offers)


def test_existing_material_suppressed_new_or_different_version_rejected(runner):
    a,b = [dict(unit=u,version="now",evidence=[dict(excerpt=p)]) for u,p in (("A","a"),("B","b"))]
    full = dict(units=[a,b],suggested=["a","b"],originals={"a":1,"b":2})
    primary = dict(units=[a])
    extra = dict(units=[b],suggested=["b"],originals={"b":2})
    runner.check_subset(full,extra,primary,{})
    for changed in (dict(units=[a,b]),dict(units=[dict(b,version="old")]),dict(suggested=["c"]),
                    dict(units=[],suggested=[],originals={}),
                    dict(originals={"b":1})):
        with pytest.raises(ValueError):
            runner.check_subset(full,dict(extra,**changed),primary,{})


def test_stop_on_first_busy_or_short_sample(runner):
    holds = []
    def run(pause,healthy):
        return runner.reserve(lambda:None,lambda _:next(healthy),pause,bool,holds.append)
    with pytest.raises(InterruptedError,match="pending"):
        run(lambda:"pending",iter([]))
    with pytest.raises(InterruptedError,match="headroom"):
        run(lambda:None,iter([True]*7+[False]))
    assert len(holds)==7
    holds.clear()
    run(lambda:None,iter([True]*8))
    assert holds==[1]*8


def test_model_budget_uses_live_low_watermark(runner):
    def probe(used):
        return runner.ModelProbe(level=lambda:1,swap=lambda:Decimal(used),released=lambda:True,
                                 activity=lambda:(9216,10**10))
    p = probe("5211.75")
    assert p.read()==1 and p.limit==Decimal("6235.75") and p.historical_limit==Decimal("3470.38")
    p = probe("1200")
    assert p.read()==1 and p.limit==Decimal("2224")


@pytest.mark.parametrize("room,writes,reason",[(2047,0,"pressure"),(8192,64,"swap"),
                                               (8192,-1,"unavailable"),(8192,63,1)])
def test_fixed_swap_total_still_detects_active_paging(runner,room,writes,reason):
    samples=iter([(8192,100<<20),(room,(100+writes)<<20),(8192,200<<20)])
    p=runner.ModelProbe(lambda:1,lambda:Decimal(6300),lambda:True,lambda:next(samples))
    assert p.read()==1
    p.next_poll=-1
    assert p.read()==reason
    if reason!=1:
        p.next_poll=-1
        assert p.read()==reason


def test_pressure_warning_stops_plain_guard_and_bad_vm_fails_closed(runner):
    session=runner.session
    levels=iter([1,2,1])
    p=session.Probe(lambda:next(levels),lambda:Decimal(4500),lambda:True,lambda:(8200,0))
    assert [p.read() for _ in range(3)]==[1,"warning","warning"]
    assert session.Probe(lambda:1,lambda:Decimal(1),lambda:True,lambda:(4095,0)).read()=="pressure"
    vm=("Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages wired down:  64.\nAnonymous pages: 128.\nPages occupied by compressor: 192.\nSwapouts: 64.\n")
    assert session.parse_activity(vm,24<<30)==(24570,1<<20)
    with pytest.raises(KeyError):
        session.parse_activity(vm.replace("Swapouts","Swapins"),24<<30)


def test_slow_cumulative_swapout_under_flat_total(runner):
    counter=iter(range(33))
    p=runner.ModelProbe(lambda:1,lambda:Decimal(6200),lambda:True,lambda:(8192,next(counter)*32<<20))
    for i in range(32):
        p.sample(i*9)
        assert not p.reason
    p.sample(32*9)
    assert p.cause=="cumulative_writes"


@pytest.mark.parametrize("cap",["3200","3470.38","4847.31","4993.94"])
def test_a_separately_assigned_scheduler_limit_still_wins(runner,cap):
    class Assigned(runner.session.Probe):
        def __init__(self):
            super().__init__(lambda:1,lambda:Decimal(cap),lambda:True,lambda:(8300,0))
            self.limit=min(self.limit,Decimal(cap))
    p=Assigned()
    assert p.read()=="swap" and p.limit==Decimal(cap) and p.historical_limit is None


def test_pause_receipt_separates_old_usage_and_actual_writes(runner):
    samples=iter([(8000,2**34),(8050,2**34+2**20),(8000,2**34+2**21)])
    p=runner.session.Probe(lambda:1,lambda:Decimal("5300"),lambda:True,lambda:next(samples))
    assert p.pause_fields(InterruptedError("private text"))["limit_mib"] is None
    p.sample(0)
    p.sample(1)
    p.sample(10)
    fields=p.pause_fields(InterruptedError("headroom"))
    assert fields["cause"]=="headroom" and fields["reason"]=="idle_or_budget"
    assert (fields["recent_out_bytes"],fields["total_out_bytes"])==(2**20,2**21)
    assert fields["swap_mib"]=="5300" and fields["limit_mib"]=="6324"
    assert "private text" not in str(p.pause_fields(InterruptedError("private text")))


def test_site_checks_recognize_a_completed_copy_not_a_change_in_progress(runner,tmp_path):
    from contexts.preflight import synchronized
    import json
    path=tmp_path/"continuity-health.json"
    assert not synchronized(path,500)
    for state in ("current","prepared","returned","changed","checking-recovery","origin-unhealthy"):
        path.write_text(json.dumps(dict(checked_at=200,state=state)))
        assert synchronized(path,500)==(state in ("current","prepared","returned"))
        assert not synchronized(path,560)
        assert not synchronized(path,199)


def test_startup_rechecks_room_and_existing_services(runner):
    from contexts.preflight import reserve
    p=SimpleNamespace(read=lambda:1,room=7680)
    seen=[]
    def sample(_):
        seen.append(p.room)
    assert reserve(p,lambda:None,lambda:True,lambda _:True,heavy=True,wait=sample)==[7680]*8
    assert len(seen)==8
    idle=iter((True,False))
    with pytest.raises(InterruptedError,match="in_use"):
        reserve(p,lambda:None,lambda:True,lambda _:next(idle),heavy=True,wait=sample)
    with pytest.raises(InterruptedError,match="headroom"):
        reserve(p,lambda:None,lambda:True,lambda _:True,heavy=True,
                wait=lambda _:setattr(p,"room",7679))
    with pytest.raises(InterruptedError,match="continuity"):
        reserve(p,lambda:None,lambda:False,lambda _:True,heavy=False,wait=sample)

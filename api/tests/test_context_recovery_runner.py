from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.research import context_retry as retry
from .test_context_retry import failed
from .test_context_reread import example,reply


@pytest.fixture(autouse=True)
def paths(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))


@pytest.mark.parametrize("status,size,level,reason", [
    (0,4,4,4), (0,4,0,0), (1,4,1,"unavailable"), (0,2,1,"unavailable"),
])
def test_native_pressure_is_fresh_and_failures_latch(monkeypatch, status, size, level, reason):
    import ctypes
    from contexts import session
    samples = iter([(0,4,1),(0,4,1),(status,size,level)])

    def read(name, value, length, new, n):
        assert name==b"kern.memorystatus_vm_pressure_level" and new is None and n==0
        rc,width,sample = next(samples)
        ctypes.cast(length, ctypes.POINTER(ctypes.c_size_t))[0] = width
        ctypes.cast(value, ctypes.POINTER(ctypes.c_int))[0] = sample
        return rc

    monkeypatch.setattr(session.sys,"platform","darwin")
    monkeypatch.setattr(session,"_sysctl",lambda:read)
    probe = session.Probe(swap=lambda:session.Decimal(1024),released=lambda:True,activity=lambda:(8192,0))
    assert [probe.read() for _ in range(4)] == [1,1,reason,reason]


class Store(dict):
    def put(self,k,value):
        assert self.setdefault(k,value)==value


def test_retry_with_lost_reply_cached_and_no_duplicate_call():
    from contexts.retry import resolve
    b,rows,r,first,base = failed()
    store = Store(base)
    request,_ = retry.prepare(b,rows,r,first,store.get)
    def ask(job,key,prompt,body,shape,authorize,limit):
        assert job==retry.VERSION and (key,prompt,body,shape,limit)==request
        if key not in store:
            worker.calls += 1
            store.put(key,reply(request,example()))
        return store[key]
    idle = lambda *args: None
    worker = SimpleNamespace(ask=ask,store=store,calls=0,maximum=0,check=idle)
    stats = SimpleNamespace(before_request=idle,after_receipt=idle)
    def read():
        return resolve(worker,stats,idle,b,rows,r,first,store.get,set())
    assert read()["state"]=="pending" and not worker.calls
    worker.maximum=4
    def trip(calls):
        assert calls==1
        raise InterruptedError
    stats.after_receipt=trip
    with pytest.raises(InterruptedError):
        read()
    worker.maximum=0
    recovered = read()
    assert recovered["state"]=="compared" and read()==recovered and worker.calls==1
    assert first["input"] not in store and store[first["failure"]]==retry.receipt(first["input"])
    store[first["input"]] = {}
    with pytest.raises(ValueError,match="conflicting_original"):
        read()


def test_never_keep_retrying_another_truncation():
    from contexts.retry import resolve
    b,rows,r,first,base = failed()
    store = Store(base)
    def ask(*args):
        worker.calls += 1
        raise ValueError("incomplete generation")
    idle = lambda *args: None
    worker = SimpleNamespace(ask=ask,store=store,calls=0,maximum=4,check=idle)
    budget = SimpleNamespace(before_request=idle,after_receipt=idle)
    def read():
        return resolve(worker,budget,idle,b,rows,r,first,store.get,set())
    outcome = read()
    assert outcome["state"]=="incomplete" and read()==outcome and worker.calls==1
    assert retry.reopen(b,rows,r,first,outcome,store.get) is None
    store[outcome["input"]] = {"injected":1}
    with pytest.raises(ValueError,match="ambiguous_result"):
        read()


def test_usage_must_include_truncated_generation_without_extraneous_traffic():
    from contexts.measure import costs,MODEL
    def log(handle,status,t):
        return dict(job=handle,key=handle,status=status,error="ValueError",
                    at=datetime.fromtimestamp(t,timezone.utc).isoformat())
    events = [log("x","started",1),log("x","failed",4),log("y","started",5),log("y","saved",6)]
    first = dict(at=4.1,model=MODEL,prompt=101,generated=770,ms=3100,stop="length",complete=False)
    second = dict(first,at=6.2,generated=799,ms=1200,stop="stop",complete=True)
    calls = [first,second]
    expected = {"x":("x","failed",770),"y":("y","saved",1200)}
    got,_ = costs(events,calls,expected)
    assert got["x"]["length"]==1 and got["x"]["generated"]==770
    assert got["y"]["calls"]==1 and got["y"]["ms"]==1200
    for changed in ([first],[first,first,second],[dict(first,stop="stop"),second],
                    [dict(first,model="other"),second],[dict(first,at=5.2),second]):
        with pytest.raises(ValueError):
            costs(events,changed,expected)
    with pytest.raises(ValueError):
        costs([events[0],*events],calls,expected)


def test_pressure_before_retry_keeps_elapsed_time_and_unreported_tokens_separate():
    from contexts.measure import costs,MODEL
    def log(status,t):
        return dict(job="y",key="request",status=status,error="InterruptedError",
                    at=datetime.fromtimestamp(t,timezone.utc).isoformat())
    events = [log("started",1),log("paused",4)]
    stopped = dict(at=4.1,model=MODEL,complete=False,ms=3030)
    pending = {"request":("y","pending",1200)}
    resumed = {"request":("y","saved",1200)}
    got,_ = costs(events,[stopped],pending)
    assert got=={"y":{"paused":1,"paused_ms":3030,"unknown_tokens":1}}
    with pytest.raises(ValueError):
        costs(events,[stopped],resumed)
    done = dict(at=20.1,model=MODEL,complete=True,ms=9040,prompt=1090,generated=801,stop="stop")
    all_events = events+[log("started",11),log("saved",20)]
    got,_ = costs(all_events,[stopped,done],resumed)
    assert got["y"]==dict(paused=1,paused_ms=3030,unknown_tokens=1,calls=1,
                          ms=9040,prompt=1090,generated=801,length=0)
    for wrong in (dict(stopped,complete=True),dict(stopped,generated=0),dict(stopped,model="other")):
        with pytest.raises(ValueError):
            costs(all_events,[wrong,done],resumed)
    with pytest.raises(ValueError):
        costs(all_events,[stopped,done],pending)


@pytest.mark.parametrize("truncated", [True,False])
def test_fixed_check_replays_saved_result_after_interruption_without_another_generation(truncated):
    from contexts.fixed_claims import resolve
    from .test_context_review import case,cr,answer
    args,archive = case()
    req,codes,parts = cr.prepare(*args)
    def ask(job,handle,prompt,body,shape,authorize,limit):
        assert job==cr.VERSION and (handle,prompt,body,shape,limit)==req
        if handle not in archive:
            worker.calls += 1
            if truncated:
                raise ValueError("incomplete generation")
            data = dict(分句={i:"A" for i in parts},判读="1",发言身份="1",语气="1",发言位置="无",范围位置="无")
            archive[handle] = answer(req,data)
        return archive[handle]
    idle = lambda *a: None
    def trip(calls):
        assert calls==1
        raise InterruptedError
    worker = SimpleNamespace(ask=ask,calls=0,maximum=0,check=idle,
                             store=SimpleNamespace(get=archive.get,put=archive.__setitem__))
    budget = SimpleNamespace(before_request=idle,after_receipt=trip)
    def read():
        return resolve(worker,budget,idle,args,set())
    assert read()["state"]=="pending" and not worker.calls
    worker.maximum = 4
    with pytest.raises(InterruptedError):
        read()
    worker.maximum = 0
    current = read()
    assert current["state"]==("incomplete" if truncated else "reviewed")
    assert bool(cr.result(*args,current)) is not truncated
    assert read()==current and worker.calls==1
    archive[args[5]["input"]] = {"unexpected":True}
    with pytest.raises(ValueError,match="conflicting_recovery"):
        read()


def test_old_swap_can_fall_but_a_new_spike_cannot_raise_limit():
    from contexts.session import Probe,Decimal
    current = [Decimal("5020.25")]
    probe = Probe(lambda:1,lambda:current[0],lambda:True,lambda:(8192,0))
    assert probe.read()==1 and probe.limit==Decimal("6044.25")
    current[0] = Decimal("2500")
    probe.next_poll=-1
    assert probe.read()==1 and probe.limit==Decimal("3524")
    current[0] += 1024
    probe.next_poll=-1
    assert probe.read()=="swap" and probe.cause=="net_growth"
    current[0] = Decimal("2500")
    assert probe.read()=="swap"
    assert Probe(lambda:4,lambda:current[0],lambda:True).read()==4
    assert Probe(lambda:None,lambda:current[0],lambda:True).read()=="pressure"
    assert Probe(lambda:1,lambda:current[0],lambda:False).read()=="operator"
    lower = Probe(lambda:1,lambda:current[0],lambda:True,lambda:(8192,0))
    assert lower()==1 and lower.limit==Decimal("3524")
    lower.next_poll = -1
    current[0] = Decimal("3524")
    with pytest.raises(InterruptedError):
        lower()
    for level,okay in ((4,True),(None,True),(1,False)):
        with pytest.raises(InterruptedError):
            Probe(lambda:level,lambda:current[0],lambda:okay)()


def test_drain_receipts_before_permitting_one_foreground_batch():
    from contexts.session import advance
    head = dict(plan="p",checkpoint="first",counts={"pending":2})
    calls = []
    def run(check,store,source,plan):
        calls.append(plan)
        if plan or store:
            head.update(checkpoint="next",counts={"pending":1})
    def tick(moved,after,ready=True):
        advance(run,lambda:None,moved,"parent",lambda:dict(head),after,"p",lambda:ready)
    with pytest.raises(ValueError,match="stale_permission"):
        tick(False,"wrong")
    assert not calls
    tick(True,"first")
    assert calls==[None]
    with pytest.raises(InterruptedError):
        tick(False,"next",False)
    assert calls==[None,None]
    head.update(checkpoint="last",counts={"pending":2})
    tick(False,"last")
    assert calls==[None,None,None,"p"]

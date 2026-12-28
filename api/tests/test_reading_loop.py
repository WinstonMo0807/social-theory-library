from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest


class Store(dict):
    def put(self,handle,value):
        assert self.setdefault(handle,value)==value


@pytest.fixture
def trial(tmp_path,monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books import reading_loop as m
    tmp_path.chmod(0o700)
    monkeypatch.setattr(m,"BASE",tmp_path)
    store = Store()
    events = []
    def save(body):
        stamp=m.key(body)
        store.put(stamp,body)
        return stamp

    def program(module):
        return m.sha(Path(module.__file__))

    private = dict(publication=False,academic_acceptance=None)
    def plan(source,audit):
        return dict(source=source,knowledge=m.key(["k",source]),layout=m.key(["l",source]),
                    priority="continuous",resume=None,program=program(m.shelf_step),
                    selection=program(m.reading_round),published=False,academic_acceptance=None,
                    counts=dict(books=58,open_books=2,need_first=0,need_second=12),
                    manual=[[42,1,1]],blocked=[42],order=[dict(book=4,root=3)],audit=audit)
    def book(n):
        return save(dict(ordinal=4,second=n))
    def collection(n):
        return save(dict(origin="same",counts=dict(lines=500,first=500,second=n,drafts=n),
                         books={str(i):book(n) if i==4 else str(i) for i in range(1,59)}))
    initial = plan(collection(0),"prior")
    step = SimpleNamespace(m=m,store=store,start=save(initial),events=events,
                           current=m.heads(initial),recover=False,stalled=False,fail="",tries=0)
    def record(where):
        events.append(where)
        if step.fail==where:
            raise InterruptedError(where)

    def read(check,out,args):
        assert args.books==1 and args.batches in (0,1)
        step.tries+=args.batches
        record("read" if args.batches else "recover")
        p=store[args.plan]
        assert m.heads(p)==step.current
        prior=store[p["source"]]
        advance = (args.batches or step.recover) and not step.stalled
        after=collection(prior["counts"]["second"]+int(advance))
        step.current=m.heads(plan(after,None))
        intent=save(dict(version="shelf-session-2",plan=args.plan,books=1,batches=args.batches,
                         program=m.shelf_session.programs(),fast=bool(args.batches),**private))
        method=("advanced" if args.batches else "recovered") if advance else (
                "unchanged" if args.batches else "verified")
        edits=[dict(book=4,root=3,before=prior["books"]["4"],after=store[after]["books"]["4"],
                    calls=args.batches)] if advance or args.batches else []
        done=dict(session=intent,disposition=method,steps=edits,calls=args.batches,
                  projections=int(advance),**dict(zip(m.HEADS,step.current)),**private)
        step.output=m.key(done)
        out.put(step.output,done)
        record("after_read")

    def control(check,out,handle):
        record("control")
        done=store[handle]
        diff=done["projections"]
        v=dict(completion=handle,source=done["source"],books=1,control_calls=0,
               delta=dict(first=0,second=diff,drafts=diff,holds=0,notes=0),
               program=program(m.verify_session),**private)
        out.put(m.key(v),v)

    def audit(check,out,after):
        record("audit")
        assert step.current[0]==after
        v=dict(program=program(m.pass_audit),**dict(zip(m.HEADS,step.current)),**private)
        out.put(m.key(v),v)

    def reorder(check,out,args):
        record("plan")
        v=plan(args.after,args.audit)
        out.put(m.key(v),v)

    monkeypatch.setattr(m,"current_heads",lambda:step.current)
    monkeypatch.setattr(m,"cold",lambda check:record("cold"))
    monkeypatch.setattr(m,"inspect",lambda *args:record("inspect"))
    monkeypatch.setattr(m.shelf_session,"run",read)
    monkeypatch.setattr(m.verify_session,"run",control)
    monkeypatch.setattr(m.pass_audit,"run",audit)
    monkeypatch.setattr(m.reading_round,"run",reorder)
    step.run=lambda count=0,**kwargs:m.drive(lambda:None,store,m.Journal(store,step.start),count,**kwargs)
    return step


def test_check_only_and_two_sequential_rounds(trial):
    t=trial
    saved=deepcopy(t.store[t.start])
    assert t.run()["reason"]=="inspected" and t.events==["inspect"]
    result=t.run(2)
    assert t.events[1:]==["cold","read","after_read","control","audit","plan"]*2
    assert result["rounds"]==result["issued"]==result["receipt_calls"]==result["verified"]==2
    assert result["source"]==t.current[0] and result["manual"]==result["blocked"]==1
    assert t.store[t.start]==saved and t.run()["plan"]==result["plan"]


@pytest.mark.parametrize("where",["control","audit","plan"])
def test_resuming_replays_only_the_incomplete_stage(trial,where):
    t=trial
    t.fail=where
    with pytest.raises(InterruptedError):
        t.run(4)
    assert t.tries==1
    t.events.clear()
    t.fail=""
    assert t.run()["rounds"]==1
    sequence=["control","audit","plan"]
    assert t.events==sequence[sequence.index(where):] and t.tries==1


def test_pressure_stops_without_automatic_retry(trial):
    trial.fail="cold"
    with pytest.raises(InterruptedError):
        trial.run(8)
    assert trial.events==["cold"] and not trial.tries


@pytest.mark.parametrize("cached",[True,False])
def test_interrupted_read_reopens_without_new_calls(trial,cached):
    t=trial
    t.fail="read"
    with pytest.raises(InterruptedError):
        t.run(4)
    t.fail=""
    t.recover=cached
    t.events.clear()
    result=t.run()
    assert t.events==["recover","after_read","control"]+(["audit","plan"] if cached else [])
    assert t.tries==1 and result["issued"]==result["receipt_calls"]==0
    assert result["rounds"]==int(cached)


def test_finished_session_can_only_be_attached_to_its_own_interruption(trial):
    t=trial
    t.fail="after_read"
    with pytest.raises(InterruptedError):
        t.run(1)
    t.fail=""
    with pytest.raises(ValueError,match="reconcile_before_resume"):
        t.run(1)
    with pytest.raises(ValueError,match="unexpected_completion"):
        t.run(1,completion=t.output)
    assert t.run(completion=t.output)["rounds"]==1 and t.tries==1
    with pytest.raises(ValueError,match="unexpected_completion"):
        t.run(completion=t.output)


def test_no_progress_never_starts_another_batch(trial):
    t=trial
    t.stalled=True
    assert t.run(4)["reason"]=="inspect_stalled_group"
    assert t.run(4)["issued"]==0 and t.tries==1


@pytest.mark.parametrize("problem",["source","layout","knowledge","program","journal","limit"])
def test_source_program_or_receipt_changes_cannot_resume(trial,problem,monkeypatch):
    t=trial
    r=t.run(1)
    if problem=="program":
        monkeypatch.setattr(t.m,"fingerprint",lambda:"other")
    elif problem=="journal":
        t.store[r["last"]]["state"]["rounds"]=50
    elif problem!="limit":
        i=t.m.HEADS.index(problem)
        t.current=tuple("other" if n==i else x for n,x in enumerate(t.current))
    with pytest.raises(ValueError):
        t.run(9 if problem=="limit" else 1)
    assert t.tries==1


@pytest.mark.parametrize("field",["calls","projections","publication","steps","academic_acceptance"])
def test_false_success_never_advances_a_plan(trial,field):
    t=trial
    t.fail="after_read"
    with pytest.raises(InterruptedError):
        t.run(1)
    bad = dict(t.store[t.output])
    bad[field]={"calls":5,"projections":0,"publication":True,"steps":[],"academic_acceptance":True}[field]
    handle=t.m.key(bad)
    t.store.put(handle,bad)
    with pytest.raises(ValueError):
        t.run(completion=handle)
    assert t.tries==1 and "control" not in t.events


@pytest.mark.parametrize("pending",[True,False])
def test_no_automatic_work_does_not_mean_academic_acceptance(trial,pending):
    t=trial
    plan=deepcopy(t.store[t.start])
    plan.update(order=[],blocked=[42] if pending else [],manual=[[42,1,1]] if pending else [])
    plan["counts"].update(open_books=int(pending),need_second=int(pending))
    t.start=t.m.key(plan)
    t.store.put(t.start,plan)
    result=t.run(2)
    assert result["reason"]==("manual_pending" if pending else "text_exhausted")
    assert result["academic_acceptance"] is None and not result["publication"]
    assert result["issued"]==0 and t.events==["inspect"]


def test_changed_queue_stops_before_any_call(trial):
    t=trial
    plan=deepcopy(t.store[t.start])
    plan["order"].append(plan["order"][0])
    t.start=t.m.key(plan)
    t.store.put(t.start,plan)
    with pytest.raises(ValueError,match="lost_edition"):
        t.run(1)
    assert not t.tries


def test_output_forwards_existing_writer_without_capturing_body(trial):
    out=trial.m.Output(trial.store)
    v={"first":1}
    out.put("h",v)
    assert out.last=="h" and out.get("h")==v and set(vars(out))=={"store","last"}
    with pytest.raises(ValueError,match="missing_output"):
        trial.m.invoke(lambda:None,trial.store,lambda c,s,a:None,None)


def test_wrong_command_path_rejected_before_io(trial):
    with pytest.raises(ValueError,match="bad_plan_id"):
        trial.m.Journal(trial.store,"../wrong")
    with pytest.raises(ValueError,match="unexpected_completion"):
        trial.run(completion="other")
    assert not trial.tries

@pytest.mark.parametrize("limit,expected",[(1,1),(2,2),(3,3)])
def test_first_round_keeps_priority_and_boundaries(trial,limit,expected):
    m = trial.m
    group = dict(root=0,stage="first",id="g",counts=dict(second=0,packets=12,need_first=24))
    part = dict(ordinal=4,edition="ed",entry=dict(bindings=[]),summary=dict(groups=[group]))
    indexed = {"source":dict(books={"ed":"book"}),"book":part}
    row = dict(book=4,root=0,stage="first",group="g",reason="numbered",second=0,first=0,
               lines=100,need_first=24)
    other = dict(book=2,lines=100,first=70,second=10)
    plan = dict(source="source",order=[row,other],groups=[row,other])
    def size():
        return m.first_batches(plan,indexed.get,lambda:None,limit)
    assert size()==expected
    group["counts"]["packets"]=11
    assert size()==min(expected,2)
    group["counts"]["packets"]=7
    assert size()==1
    group["counts"]["packets"]=12
    other["first"]=14
    assert size()==1
    other["first"]=70
    row["repair"]=[1]
    assert size()==1
    row.pop("repair")
    row["stage"]="second"
    assert size()==1


@pytest.mark.parametrize("wrong",["snapshot","bindings","graph","ledger","skipped","extra","calls",
                                  "drafts","second","size","first_only","book","good"])
def test_every_lease_must_add_only_the_next_four_inputs(trial,wrong):
    m = trial.m
    packets = [dict(input=str(i),start=2*i,stop=2*i+2) for i in range(16)]
    tables = {"queue":{"runs":[dict(packets=packets)]}}
    steps = []
    for i in range(4):
        count = i*4
        tables["l"+str(i)]=dict(replies={str(j):"answer" for j in range(count)})
        group = dict(id="g",root=0,runs=[0],stage="first",counts=dict(first=2*count,second=0,drafts=0))
        tables[i]=dict(ordinal=4,queue="queue",legacy="old",edition="e",
                       entry=dict(snapshot="s",ledger="l"+str(i),graph="g",bindings=[]),
                       summary=dict(groups=[group]))
        if i:
            steps.append(dict(before=i-1,after=i,calls=4,first_only=True,root=0,book=4,**group["counts"]))
    if wrong=="good":
        m.verify_first_steps(tables.get,steps)
        return
    if wrong in ("snapshot","bindings","graph"):
        tables[2]["entry"][wrong]="changed"
    elif wrong=="ledger":
        tables["l2"]["replies"]["2"]="changed"
    elif wrong in ("extra","skipped"):
        tables["l2"]["replies"]["15"]="answer"
        if wrong=="skipped":
            tables["l2"]["replies"].pop("6")
    else:
        steps[1][{"size":"first"}.get(wrong,wrong)]=1
    with pytest.raises(ValueError,match="different_batch"):
        m.verify_first_steps(tables.get,steps)


@pytest.mark.parametrize("limit",[-1,0,4,True,1.0])
def test_first_limit_is_bounded(trial,limit):
    with pytest.raises(ValueError,match="batch_limit"):
        trial.run(4,first_limit=limit)
    assert not trial.tries


@pytest.mark.parametrize("stage",["ready","reading","audit","control","attention"])
def test_upgrade_only_at_verified_predecessor_boundary(trial,monkeypatch,stage):
    m = trial.m
    program = m.fingerprint
    reader = m.shelf_session.programs
    previous = m.session_programs(previous=True)
    monkeypatch.setattr(m.shelf_session,"programs",lambda:previous)
    monkeypatch.setattr(m,"fingerprint",lambda:m.driver_signature(m.PREVIOUS_DRIVER))
    outcome = trial.run(1)
    old = m.Journal(trial.store,trial.start)
    if stage!="ready":
        old.save(**dict(old.state,stage=stage))
    monkeypatch.setattr(m,"fingerprint",program)
    monkeypatch.setattr(m.shelf_session,"programs",reader)
    if stage=="ready":
        recovered = trial.run()
        assert recovered["plan"]==outcome["plan"] and recovered["last"]==outcome["last"]
        assert recovered["issued"]==0 and trial.tries==1
        assert trial.run(1)["rounds"]==2
    else:
        with pytest.raises(ValueError,match="different_run"):
            trial.run()
        assert trial.tries==1


def test_upgrade_rejects_mixed_driver_and_reader_even_at_ready(trial,monkeypatch):
    m=trial.m
    with monkeypatch.context() as patch:
        patch.setattr(m,"fingerprint",lambda:m.driver_signature(m.PREVIOUS_DRIVER))
        trial.run(1)
    with pytest.raises(ValueError,match="different_reader"):
        trial.run()
    assert trial.tries==1


def test_coalesced_first_batches_never_expand_requested_allowance(trial,monkeypatch):
    m = trial.m
    observed = []
    def choose(plan,fetch,check,limit):
        observed.append(limit)
        return limit
    def stop(check,store,args):
        assert args.batches==2 and args.books==1
        raise InterruptedError("headroom")
    monkeypatch.setattr(m,"first_batches",choose)
    monkeypatch.setattr(m.shelf_session,"run",stop)
    with pytest.raises(InterruptedError,match="headroom"):
        trial.run(2,first_limit=3)
    assert observed==[2] and trial.events==["cold"]
    assert m.Journal(trial.store,trial.start).state["stage"]=="reading"

def second_chain(m):
    target = dict(book=46, root=0, group="chapter", first=12, second=2, lines=12,
                  need_first=0, need_second=10, reason="numbered", stage="second")
    other = dict(book=4, first=25, second=18, lines=30)
    groups = [target, dict(book=46, first=0, second=0, lines=60), other]
    plan = dict(order=[target, other], groups=groups, manual=[[42, 1, 1]], source="source")
    packets = [dict(input="p", start=0, stop=12)]
    store = {"q": dict(runs=[dict(packets=packets)]), "source": dict(books={"volume": 0})}
    store["intent"] = dict(version="shelf-session-2", plan="plan", books=1, batches=3,
                           fast=True, program=m.shelf_session.programs(),
                           publication=False, academic_acceptance=None)
    steps, bindings = [], []
    for index, (a, b) in enumerate(((0, 2), (2, 6), (6, 9), (9, 12))):
        bindings.append(["p", a, b, str(index), "receipt", "record"])
        counts = dict(first=12, second=b, need_first=0, need_second=12-b, lines=12, drafts=index)
        group = dict(root=0, id="chapter", runs=[0], counts=counts,
                     stage="second" if b < 12 else "review")
        runs = [dict(root=0, gaps=[["second", 0, b, 12]] if b < 12 else [])]
        store[index] = dict(ordinal=46, edition="volume", queue="q", legacy="older",
                            entry=dict(snapshot="a", ledger="ledger", graph=index,
                                       bindings=deepcopy(bindings), private=[x[3] for x in bindings]),
                            summary=dict(groups=[group], runs=runs))
        if index:
            steps.append(dict(book=46, root=0, before=index-1, after=index, first_only=False,
                              first=12, second=b, drafts=index, calls=4 if b < 12 else 1))
    store["done"] = dict(session="intent", source="next", projections=1, calls=9, steps=steps,
                         disposition="advanced", publication=False, academic_acceptance=None)
    return plan, store, steps


@pytest.mark.parametrize("case", ["priority", "other", "manual", "first", "recovery", "empty", "good"])
def test_second_batch_admission_remains_local(trial, case):
    m = trial.m
    plan, _, _ = second_chain(m)
    target, other = plan["order"]
    if case == "priority":
        other.update(first=8, second=0)
    if case == "other":
        target["reason"] = "started"
    if case == "manual":
        plan["manual"].append([46, 0, 1])
    if case == "first":
        target["need_first"] = 1
    if case == "recovery":
        target["repair"] = [["p", 4, 5, "retry"]]
    if case == "empty":
        target["second"] = 0
    assert m.second_batches(plan, 1) == 1
    assert m.second_batches(plan, 3) == (3 if case == "good" else 1)


@pytest.mark.parametrize("bad", ["gap", "edition", "legacy", "snapshot", "ledger", "binding",
                                 "private", "overlap", "elsewhere", "skipped", "duplicated",
                                 "omitted", "calls", "count", "false_stage", "start", "good"])
def test_check_every_second_pass_step(trial, bad):
    m = trial.m
    plan, store, steps = second_chain(m)
    entry = store[2]["entry"]
    if bad in ("edition", "legacy"):
        store[2][bad] = "other"
    if bad in ("snapshot", "ledger"):
        entry[bad] = "other"
    if bad == "gap":
        store[2]["summary"]["runs"][0]["gaps"][0][2] -= 1
    if bad == "binding":
        entry["bindings"][0][4] = "other"
    if bad == "private":
        entry["private"].append("other")
    if bad == "overlap":
        entry["bindings"][-1][1] -= 1
    if bad == "elsewhere":
        entry["bindings"][-1][0] = "q"
    if bad == "skipped":
        steps[-1]["before"] = 1
    if bad == "duplicated":
        entry["bindings"].append(entry["bindings"][-1])
    if bad == "omitted":
        steps.pop()
        store["done"]["calls"] = 8
    if bad == "calls":
        steps[0]["calls"] = 0
        store["done"]["calls"] = 5
    if bad == "count":
        steps[1]["drafts"] += 1
    if bad == "false_stage":
        steps[1]["first_only"] = True
    if bad == "start":
        store["source"]["books"]["volume"] = 1
    def validate():
        return m.validate_completion(store.__getitem__, "plan", plan, "done", 3)
    if bad == "good":
        assert validate()["calls"] == 9
    else:
        with pytest.raises(ValueError):
            validate()


def test_stalled_second_reading_may_end_early_but_cannot_continue(trial):
    m = trial.m
    plan, store, steps = second_chain(m)
    steps[1] = dict(steps[0], before=1, after=1)
    steps.pop()
    store["done"].update(calls=8, disposition="unchanged")
    def validate():
        return m.validate_completion(store.__getitem__, "plan", plan, "done", 3)
    assert validate()["disposition"] == "unchanged"
    steps.append(dict(steps[1]))
    store["done"]["calls"] = 12
    with pytest.raises(ValueError):
        validate()


@pytest.mark.parametrize("limit", [-1, 0, 4, True, 2.5])
def test_reject_invalid_second_batch_limits(trial, limit):
    with pytest.raises(ValueError, match="batch_limit"):
        trial.run(2, second_limit=limit)
    assert trial.tries == 0


def test_second_batch_cap_and_pressure_hold(trial, monkeypatch):
    m = trial.m
    def stop(check, store, args):
        assert args.batches == 2 and args.books == 1
        raise InterruptedError("pressure")
    monkeypatch.setattr(m, "second_batches", lambda plan, limit: limit)
    monkeypatch.setattr(m.shelf_session, "run", stop)
    with pytest.raises(InterruptedError, match="pressure"):
        trial.run(2, second_limit=3)
    assert m.Journal(trial.store, trial.start).state == dict(
        stage="reading", plan=trial.start, rounds=0, batches=2)
    assert trial.events == ["cold"]

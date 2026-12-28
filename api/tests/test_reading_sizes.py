from pathlib import Path

import pytest


@pytest.fixture
def sizes(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from maintenance import reading_sizes
    return reading_sizes


def test_only_append_on_same_authorized_shelf(sizes):
    before = dict(origin={"code":"a"},books={str(i):str(i) for i in range(58)})
    old = dict(edition="3",ordinal=4,queue="q",legacy="l",
               entry=dict(ledger="first",snapshot="s",bindings=[["anchor",1,4,"input","answer","id"]]))
    new = dict(old,entry=dict(old["entry"],ledger="next",bindings=old["entry"]["bindings"]+
                                                               [["other",4,8,"i","a","b"]]))
    receipts = {"3":old, "new":new, "first":{"replies":{"p":"v"}}, "next":{"replies":{"p":"v","r":"w"}}}
    current = dict(before,books=dict(before["books"],**{"3":"new"}))
    def check():
        sizes.extend_scope(receipts.__getitem__,before,current,lambda:None)
    check()
    for changes in [dict(ordinal=5),dict(edition="4"),dict(queue="q2"),dict(legacy="x"),
                    dict(entry=dict(new["entry"],snapshot="moved")),
                    dict(entry=dict(new["entry"],bindings=[]))]:
        receipts["new"] = dict(new,**changes)
        with pytest.raises(ValueError):
            check()
    receipts["new"] = new
    receipts["next"]["replies"]["p"]="changed"
    with pytest.raises(ValueError):
        check()
    current["books"].pop("57")
    with pytest.raises(ValueError,match="changed_shelf"):
        check()


def test_successor_requires_same_completed_chain_and_rechecks_head(sizes,monkeypatch):
    from types import SimpleNamespace
    loop = sizes.costs.loop
    pointer = {"checkpoint":"end2"}
    saved = dict(start="start",program="driver",publication=False,academic_acceptance=None)
    rows = dict(end2=dict(saved,previous="middle"),middle=dict(saved,previous="end"),plan={"source":"new"})
    state = dict(stage="ready",plan="plan")
    journal = SimpleNamespace(name="journal",pointer=dict(pointer),state=state,fetch=rows.__getitem__,
                              program="driver")
    monkeypatch.setattr(loop,"Journal",lambda *args:journal)
    monkeypatch.setattr(loop,"validate_plan",lambda p:None)
    monkeypatch.setattr(loop.desk,"last",lambda path:pointer)
    def run():
        return sizes.successor(lambda:None,None,"start","end")
    plan,fresh = run()
    assert plan==rows["plan"]
    pointer.update(checkpoint="advanced")
    with pytest.raises(ValueError,match="moved_journal"):
        fresh()
    rows["middle"].update(previous=None)
    with pytest.raises(ValueError,match="unrelated_endpoint"):
        run()
    state["stage"]="reading"
    with pytest.raises(ValueError,match="unfinished_round"):
        run()


def test_split_does_not_count_parent_twice(sizes):
    groups={}
    sizes.register(groups,6,"root",dict(ms=36000,complete=False),False,True)
    for i in range(2):
        sizes.register(groups,3,"part",dict(ms=14000,complete=True),True,False)
    assert groups["root"][6]["fully_recovered"]==1
    assert groups["root"][6]["saved_sentences"]==0
    assert groups["part"][3]["saved_sentences"]==6
    assert groups["part"][3]["requests"]==2
    assert groups["part"][3]["clipped_ms"]==0
    assert groups["root"][6]["clipped_ms"]==36000


@pytest.mark.parametrize("width,kind,complete,recovered",
                         [(0,"root",True,False),(10,"part",False,True),(True,"root",True,False),
                          (2,"other",True,False),(1,"retry",False,False),(5,"root",True,True)])
def test_reject_wrong_size_and_unverified_completion(sizes,width,kind,complete,recovered):
    with pytest.raises(ValueError):
        sizes.register({},width,kind,dict(ms=24000,complete=True),complete,recovered)


def test_identify_attempts_by_job_within_closed_window(sizes,monkeypatch):
    report={"counts":{"second_requests":1}}
    monkeypatch.setattr(sizes.costs,"summarize",lambda *args:report)
    windows=[dict(edition=6,first=8,control_at=28)]
    jobs=[(10,dict(job="ordered-role",status="saved",key="a")),
          (17,dict(job="ordered-units",status="started",key="b")),
          (21,dict(job="ordered-units",status="failed",key="b"))]
    model=[dict(at=10.3),dict(at=21.5)]
    args=(windows,jobs,model,"model",lambda:None)
    assert sizes.timed_calls(report,*args)=={"b":(6,model[-1])}
    with pytest.raises(ValueError,match="changed_costs"):
        sizes.timed_calls({"counts":{"second_requests":2}},*args)
    jobs.append(jobs[-1])
    model.append(dict(at=21.8))
    with pytest.raises(ValueError,match="duplicate_attempt"):
        sizes.timed_calls(report,*args)

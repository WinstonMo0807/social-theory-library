from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import pytest

from catalog.services.academic_reading import digest
from catalog.services.research.worksheet_holds import WorksheetHolds
from .test_ordered_wiki import Journal, Native, send
from .test_worksheet_cycle import four
from .test_worksheet_sources import setup


@pytest.fixture
def pilot(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books import worksheet_overlap
    return worksheet_overlap


def basis():
    graph,record,_,bound,a,b,current=setup()
    case=dict(voice="未明",hold=False,reasons=[],publication_eligible=False,retrieval_eligible=False)
    findings={a:dict(case,reasons=["reported"]),b:case}
    view=WorksheetHolds(bound.sheet,bound.sheet.render(),current,findings,{a,b},[record])
    return view,current,next(iter(view.uses))


def test_two_disputes_of_one_sentence_do_not_free_each_other():
    view,base,ref=basis()
    partial,x=view.project({"a":ref,"b":ref},lambda:None)
    again,y=view.project({"b":ref},lambda:None)
    assert partial==again and x["open_cases"]==2 and y["open_cases"]==x["sources"]==1
    assert x["held"]==x["cited"]+x["context_only"]==2 and not x["visible"]
    assert "https://" not in partial["draft"]["content"]
    assert view.project({},lambda:None)[0]==base


def test_never_use_stale_case_or_source_mapping():
    view,_,ref=basis()
    with pytest.raises(ValueError):
        view.project({"a":"another"},lambda:None)
    cases={"a":ref}
    callbacks=[]
    def race():
        if callbacks:
            cases.clear()
        callbacks.append(True)
    with pytest.raises(ValueError):
        view.project(cases,race)
    view.uses.pop(ref)
    with pytest.raises(ValueError):
        view.project({},lambda:None)


def test_exercise_requires_partial_overlap_not_just_a_shared_name(pilot):
    rows=dict(a=({"x"},{"y"}),b=({"z"},{"y"}),c=(set(),{"x","z"}))
    assert pilot.choose(rows,set())==("a","b")
    with pytest.raises(RuntimeError):
        pilot.choose(rows,{"z"})


def example(pilot):
    pages=four()
    def subset(p,keep,suffix):
        page=deepcopy(p)
        d=page["draft"]
        d["content"]+="\n\n> "+suffix
        d["dependencies"]=[x for i,x in enumerate(d["dependencies"]) if i in keep]
        d["revision"]=digest([d["content"],d["dependencies"]])
        return page
    for p in (pages[1],pages[3]):
        d=p["draft"]
        d["dependencies"].extend([["three","C"],["four","D"]])
        d["revision"]=digest([d["content"],d["dependencies"]])
    pages.extend([subset(pages[3],{1},pilot.prior.DRILL),pages[3]])
    for keep,note in zip(({0,3},{3},{2,3}),pilot.NOTES,strict=True):
        pages.append(subset(pages[3],keep,note))
    pages.append(pages[5])
    remote=Native()
    previous=pilot.prior.Continuation(Journal(),Journal())
    for i,p in enumerate(pages[:6],1):
        send(remote,previous.previous if i<=4 else previous,p)
    return pages,pilot.Continuation(previous,Journal()),remote


@pytest.mark.parametrize("lost",[7,8,9,10])
def test_reconnect_after_lost_ack_does_not_duplicate_an_earlier_version(pilot,lost):
    pages,j,r=example(pilot)
    for p in pages[6:lost-1]:
        send(r,j,p)
    before=deepcopy(r.rows[:6])
    r.interrupt=True
    with pytest.raises(TimeoutError):
        send(r,j,pages[lost-1])
    assert pilot.prefix(r.kb,pages,j)==lost-1
    r.interrupt=False
    pilot.prior.write_series(pages,j,r,lambda:None)
    assert pilot.prefix(r.kb,pages,j)==10 and r.rows[:6]==before
    assert pilot.prior.write_series(pages,j,r,lambda:None)==["complete","complete"]
    assert len(r.rows)==10 and r.rows[-1]["content"]==r.rows[5]["content"]


@pytest.mark.parametrize("fault",["foreign","edited","stale","missing","history","early","wrong_order"])
def test_reject_drift_before_writing(pilot,fault):
    pages,j,r=example(pilot)
    send(r,j,pages[6])
    if fault=="foreign":
        r.rows[-1]["id"]="other"
    if fault=="edited":
        r.rows[-1]["last_edit_source"]="manual"
    if fault=="stale":
        j.following.entries[7,"verified"]["proof"]="another"
    if fault=="missing":
        j.previous.following.entries.pop((6,"verified"))
    if fault=="history":
        r.rows[1]["content"]="other"
    if fault=="early":
        pages[8]=pages[9]
    if fault=="wrong_order":
        pages[8],pages[7]=pages[7],pages[8]
    with pytest.raises((ValueError,RuntimeError)):
        pilot.prefix(r.kb,pages,j)
        pilot.prior.write_series(pages,j,r,lambda:None)
    assert len(r.rows)==7


def test_conditional_only_and_vue_selector(pilot):
    script=pilot.driver()
    assert "page.version===10" in script and "v1(?![0-9])" in script
    assert "refresh++;return route.abort()" in script and "if(u.origin!==base)" in script
    pages,j,_=example(pilot)
    for n in (True,0,1,4,5,6,11):
        with pytest.raises(RuntimeError):
            j.put(n,"intent",{})
    client=object.__new__(pilot.Client)
    spec=pages[0]["spec"]
    client.pages,client.slug,client.calls,client.page=pages,spec["slug"],0,"target"
    calls=[]
    def put(path,headers,json):
        calls.append((path,json))
        return SimpleNamespace(status_code=409)
    client.c=SimpleNamespace(session=SimpleNamespace(put=put))
    client.private=client.recheck=lambda:None
    for n in (True,0,6,7,8,9,10):
        with pytest.raises(RuntimeError,match="outside_plan"):
            client.apply(spec,"wrong",n)
    with pytest.raises(RuntimeError,match="revision_conflict"):
        client.apply(spec,pages[6]["draft"]["content"],6)
    assert len(calls)==1 and calls[0][1]["version"]==6


@pytest.mark.parametrize("fault",["none","one_sample","bad_repeat","interrupted","out_of_order"])
def test_overlap_telemetry_requires_stopped_before_and_after(pilot,tmp_path,monkeypatch,fault):
    import json
    from books import verify_worksheet_cycle as audit
    folder=tmp_path/"overlap-delivery-1"
    folder.mkdir(mode=0o700)
    monkeypatch.setattr(audit,"FOLDER",tmp_path)
    static=folder/"WeKnora.before"
    static.write_bytes(b"test fixture")
    seal="trial"
    stages=[
        dict(stage="selected",seal=seal,directory=folder.name,at=1),
        dict(stage="headroom",samples=[1]*5),dict(stage="login",normal=True),
        dict(stage="verified",versions=10,first=6,writes=4,repeat_writes=int(fault=="bad_repeat"),
             states=["written","complete"]*4,publication=False),
        dict(stage="shutdown",inactive=True,restored=audit.sha(static)),
        dict(stage="complete",at=7,seal=seal,models=0,production=False,versions=10)]
    if fault=="interrupted":
        stages.pop()
    if fault=="out_of_order":
        stages[3],stages[4]=stages[4],stages[3]
    rows=[]
    for phase in ("A_before","B","A_after"):
        running=phase=="B"
        services=[dict(name=str(k),state="ready" if running else "stopped",rss=100 if running else 0)
                  for k in range(7)]
        rows.extend([dict(phase=phase,services=services,metrics=dict(memory=1000,swap=2))]*6)
    if fault=="one_sample":
        rows.pop()
    for name,data in (("steps",stages),("resource",rows)):
        (folder/(name+".jsonl")).write_text("\n".join(json.dumps(v) for v in data))
    if fault=="none":
        result=audit.evidence(folder,seal,"delivery",overlap=True)
        assert result["observations"]==18 and result["peak"]==700 and result["swap_change"]==0
    else:
        with pytest.raises(RuntimeError):
            audit.evidence(folder,seal,"delivery",overlap=True)

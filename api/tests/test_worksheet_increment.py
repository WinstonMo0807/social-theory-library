from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import worksheet_increment as delta
from .test_citation_changes import Native
from .test_annotated_holds import opened
from .test_worksheet_evidence import fixture,guard


@pytest.fixture
def trial(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for path in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books import worksheet_increment
    return worksheet_increment


def test_overlap_must_actually_involve_a_new_draft_and_two_distinct_sides():
    uses={"a":({"one","both"},set()),"b":({"two"},{"both"}),"c":(set(),{"both","three"})}
    assert delta.select_pair(uses,{"both"},guard)==("a","b")
    with pytest.raises(ValueError,match="no_new_overlap"):
        delta.select_pair(uses,{"one"},guard)
    with pytest.raises(ValueError,match="no_new_overlap"):
        delta.select_pair(dict(uses,b=({"both"},set())),{"both"},guard)
    with pytest.raises(ValueError,match="ambiguous_witness"):
        delta.select_pair(dict(uses,a=({"one"},{"one"})),{"both"},guard)


def test_drill_notice_preserves_original_body_and_dependency_identity():
    view=opened(fixture())
    result=view.original
    before=deepcopy(result.page)
    after=delta.stamp(result,delta.DRILL[1])
    assert after["spec"]==before["spec"] and before==result.page
    draft=after["draft"]
    assert draft["content"].endswith(before["draft"]["content"])
    assert draft["dependencies"]==before["draft"]["dependencies"]
    assert draft["revision"]==digest([draft["content"],draft["dependencies"]])
    with pytest.raises(ValueError,match="unexpected_notice"):
        delta.stamp(SimpleNamespace(page=after),delta.DRILL[1])


@pytest.mark.parametrize("reason",["no_addition","changed_older","hidden","revision","access","role"])
def test_old_draft_must_still_be_authorized_and_unchanged(reason):
    args=fixture()
    full=opened(args)
    old_args=deepcopy(args)
    if reason!="no_addition":
        old_args[-1].pop()
    prior=opened(old_args)
    uid=next(iter(prior.original.scope))
    if reason=="changed_older":
        prior.inputs[2].blocks[uid]+="改"
    if reason=="revision":
        prior.inputs[0].snapshot="other"
    if reason=="access":
        args[0].source["access"]="restricted"
    if reason=="hidden":
        args[-1].remove(uid)
    if reason=="role":
        args[3][uid]["hold"]=True
    with pytest.raises(ValueError,match="unavailable_update|changed_previous_block"):
        delta.compare(prior,full,guard,guard,None)


def scripted():
    seed=opened(fixture()).original.page
    def version(i):
        draft=seed["draft"]
        content=str(i)+"\n"+draft["content"]
        deps=draft["dependencies"]
        return dict(seed,draft=dict(draft,content=content,revision=digest([content,deps])))
    return [version(i) for i in (1,2,3,4,5,2)]


class Recorder(Native):
    def __init__(self):
        super().__init__()
        self.calls=0

    def apply(self,*args):
        self.calls+=1
        return super().apply(*args)


def test_unacknowledged_fourth_write_reopens_disk_and_does_not_resend(trial,tmp_path):
    session=Recorder()
    pages=scripted()
    journal=trial.Journal(tmp_path)
    initial=trial.transition(session.kb,pages,journal,session,guard)
    assert initial==dict(first=0,writes=6,interrupted=True,recovered=1,repeat_writes=0,confirmed=6)
    assert [r["version"] for r in session.rows]==list(range(1,7))
    files={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    assert len(files)==12 and all(b"content" not in b for b in files.values())
    session.calls=0
    done=trial.transition(session.kb,pages,trial.Journal(tmp_path),session,guard)
    assert not done["writes"] and session.calls==0 and done["first"]==6
    assert {p.name:p.read_bytes() for p in tmp_path.iterdir()}==files


@pytest.mark.parametrize("n",[1,2,3,4,5,6])
def test_resume_after_an_actual_transport_timeout_on_any_revision(trial,tmp_path,n):
    remote=Recorder()
    journal=trial.Journal(tmp_path)
    pages=scripted()
    if n>1:
        trial.cycle.write_series(pages[:n-1],journal,remote,guard)
    remote.interrupt=True
    with pytest.raises(TimeoutError):
        trial.cycle.write_series(pages[:n],journal,remote,guard)
    assert len(remote.rows)==n
    remote.interrupt=False
    remote.calls=0
    trial.transition(remote.kb,pages,trial.Journal(tmp_path),remote,guard)
    assert remote.calls==6-n and len(remote.rows)==6


@pytest.mark.parametrize("change",["body","manual","published","identity","metadata","past","before"])
def test_foreign_revision_is_never_overwritten(trial,tmp_path,change):
    remote=Recorder()
    journal=trial.Journal(tmp_path)
    pages=scripted()
    trial.cycle.write_series(pages[:3],journal,remote,guard)
    remote.calls=0
    if change=="body": remote.rows[-1]["content"]="署名"
    if change=="manual": remote.rows[-1]["last_edit_source"]="user"
    if change=="published": remote.rows[-1]["status"]="published"
    if change=="identity": remote.rows[-1]["id"]="other"
    if change=="metadata": remote.rows[-1]["page_metadata"]={}
    if change=="past": remote.rows[0]["content"]="旧稿被改"
    if change=="before": remote.rows.pop()
    with pytest.raises((ValueError,RuntimeError)):
        trial.transition(remote.kb,pages,journal,remote,guard)
    assert not remote.calls and not journal.read(4,"intent")


def test_scope_changes_between_intent_and_write_leave_no_remote_write(trial,tmp_path):
    remote=Recorder()
    journal=trial.Journal(tmp_path)
    def check():
        if journal.read(1,"intent"):
            raise PermissionError
    with pytest.raises(PermissionError):
        trial.transition(remote.kb,scripted(),journal,remote,check)
    assert not remote.rows and journal.read(1,"intent") and not journal.read(1,"verified")


@pytest.fixture
def viewer(trial,monkeypatch):
    import wiki_increment_desk as desk
    summary=dict(before=2,added=4,current=6,shared_added=1,stages=[dict(visible=i,links=i*2)
                 for i in (2,6,4,3,5,6)])
    plan=dict(production=False,academic_acceptance=None,stages=[1,2,3,4,5,2],results=summary)
    trace=dict(first=0,confirmed=6,interrupted=True,recovered=1,writes=6,repeat_writes=0,publication=False)
    vue=dict(draft=True,notice=True,readerMatch=True,links=12,checks=[True]*5,manual=0,active=1,
             automatic=6,rows=6)
    monkeypatch.setattr(desk.history,"runs",lambda *_:(dict(verified=trace),dict(verified=dict(urls=12),
                      wikiDraft=dict(response=dict(value=vue)))))
    return desk,plan,trace,vue


@pytest.mark.parametrize("fault",["published","different_end","baseline","overlap","missed","missing_receipt",
                                  "browser","manual","broken_links","history","wrong_head"])
def test_handoff_requires_complete_server_and_native_view(viewer,fault):
    desk,plan,trace,vue=viewer
    assert desk.verified_records(plan,{})==plan["results"]
    if fault=="published": plan["production"]=True
    if fault=="different_end": plan["stages"][-1]=7
    if fault=="baseline": plan["results"]["before"]=1
    if fault=="overlap": plan["results"]["shared_added"]=0
    if fault=="missed": trace["repeat_writes"]=1
    if fault=="missing_receipt": trace["recovered"]=0
    if fault=="browser": vue["notice"]=False
    if fault=="manual": vue["manual"]=1
    if fault=="broken_links": vue["readerMatch"]=False
    if fault=="history": vue["checks"][2]=False
    if fault=="wrong_head": vue["active"]=0
    with pytest.raises(ValueError):
        desk.verified_records(plan,{})

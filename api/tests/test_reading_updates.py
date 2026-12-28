"""Unpublished drafts and reading routes share a single versioned withdrawal set."""
import pytest

from catalog.services.research.reading_updates import DraftUpdates
from catalog.services.retrieval.reading_dependencies import ReadingDependencies
from .test_citation_changes import Journal, Native
from .test_ordered_routes import ext, guard, guide, inputs, wiki


def bundle():
    book,record,view,old,windows=inputs()
    data=ext.extend(book,[record],view,old,"g",windows,guard)
    index=ReadingDependencies(guide([data]),guard)
    public={tuple(book.source[k] for k in ("edition","asset","rev"))}
    page=wiki.ReadingPage(book,[record],0,guard)
    dep,=wiki.selected_dependencies(view,record["entries"][0])
    return index,public,page,dep


def prepare():
    index,public,page,dep=bundle()
    state=[1,set()]
    batch=DraftUpdates(index,[page],public,lambda:tuple(state),guard)
    group,=batch.pending
    assert len(batch.refresh(lambda _:True,guard,limit=3))==2
    return batch,state,group,page,dep


def test_authorized_guide_and_all_projected_units_required():
    index,public,page,_=bundle()
    for sheets,sources in (([page],set()),([],public),([page,page],public)):
        with pytest.raises(ValueError):
            DraftUpdates(index,sheets,sources,lambda:(1,set()),guard)


def test_held_excerpt_removes_only_one_independent_claim_and_returns_after_verification():
    batch,state,group,page,dep=prepare()
    a,b=page.blocks
    journal,native=Journal(),Native()
    def send():
        return batch.deliver(lambda k:(journal,native),guard,limit=1)
    assert send()==((group,"written"),)
    state[:]=[2,{dep}]
    assert not batch.readings.get(a) and batch.readings.get(b)
    with pytest.raises(ValueError,match="pending_recheck"):
        send()
    assert len(native.rows)==1 and batch.pending=={group}
    assert batch.refresh(lambda _:pytest.fail("held"),guard,limit=1)==(a,)
    assert send()==((group,"written"),)
    assert send()==()
    body=native.read()["content"]
    assert page.blocks[a] not in body and page.blocks[b] in body
    state[:]=[3,set()]
    with pytest.raises(ValueError):
        batch.refresh(lambda _:False,guard,limit=1)
    assert not batch.readings.get(a)
    assert batch.refresh(lambda _:True,guard,limit=1)==(a,)
    assert send()==((group,"written"),)
    assert native.read()["content"]==native.rows[0]["content"]
    state[:]=[4,{"g"}]
    assert send()==() and batch.readings.blocked.routes and not batch.held


def test_older_lost_ack_followed_by_withdrawal_does_not_skip_new_version():
    batch,state,group,page,dep=prepare()
    journal,native=Journal(),Native()
    native.interrupt=True
    def send():
        return batch.deliver(lambda k:(journal,native),guard,limit=1)
    with pytest.raises(TimeoutError):
        send()
    native.interrupt=False
    assert batch.pending=={group} and len(native.rows)==1
    state[:]=[2,{dep}]
    batch.refresh(lambda _:True,guard,limit=1)
    assert send()==((group,"written"),)
    assert len(native.rows)==2 and native.read()["content"]==page.render([dep])["draft"]["content"]
    assert not batch.pending and journal.read(2,"verified")


def test_midflight_change_does_not_mark_worksheet_as_current():
    batch,state,group,page,dep=prepare()
    journal,native=Journal(),Native()
    def change(k):
        state[:]=[2,{dep}]
        return journal,native
    with pytest.raises(ValueError):
        batch.deliver(change,guard,limit=1)
    assert batch.pending=={group} and not native.rows and not journal.entries


def test_manual_changes_and_unverified_replacements_stop_rebuild():
    batch,state,group,page,dep=prepare()
    j,n=Journal(),Native()
    def send():
        batch.deliver(lambda _:(j,n),guard,limit=1)
    send()
    n.rows[-1]["last_edit_source"]="manual"
    state[:]=[2,{dep}]
    batch.refresh(lambda _:True,guard,limit=1)
    with pytest.raises(ValueError,match="foreign_version"):
        send()
    assert batch.pending=={group} and len(n.rows)==1
    page.heading="different"
    with pytest.raises(ValueError,match="changed_worksheet"):
        batch.desired(group)

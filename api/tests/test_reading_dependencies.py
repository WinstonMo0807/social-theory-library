from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from catalog.services.retrieval.reading_dependencies import ReadingDependencies, CurrentReadings
from catalog.services.retrieval import parallel_reading as side
from .test_reading_routes import setup,guide,guard


def fixture():
    src,local,remote=setup()
    local["paths"].append(dict(local["paths"][0],unit="another",deps=["another","other_request"]))
    source=guide([local,remote])
    index=ReadingDependencies(source,guard)
    status=[1,set()]
    live=CurrentReadings(index,lambda:tuple(status))
    assert not live.available(guard).positions
    assert set(live.refresh(lambda _:True,guard,limit=2))=={"u","another"}
    return src,source,index,status,live


@pytest.mark.parametrize("off",["input","before","u","book"])
def test_withdraw_one_interpretation_and_resume(off):
    src,base,index,status,live=fixture()
    shared=live.get("another")
    first=live.get("u")
    offer,=base.suggest("正当性",base.scope,"g")
    assert live.allows(offer)
    assert not live.allows(replace(offer,document="w1"))
    assert not live.allows(replace(offer,via="another"))
    status[:]=[2,{off}]
    assert live.get("u") is None and live.get("another") is shared
    assert not live.allows(offer)
    view=live.available(guard)
    assert set(view.positions)=={src} and not view.suggest("正当性",view.scope,"g")
    assert all(p=="another" for p in (v["unit"] for v in view.paths[src]))
    assert live.refresh(lambda _:pytest.fail("must not read held content"),guard,limit=1)==("u",)
    status[:]=[3,set()]
    def pause():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        live.refresh(lambda _:True,pause,limit=1)
    assert not live.allows(offer)
    with pytest.raises(ValueError):
        live.refresh(lambda _:None,guard,limit=1)
    assert live.pending=={"u"}
    assert live.refresh(lambda _:True,guard,limit=1)==("u",)
    assert live.get("u")==first and live.get("another") is shared and live.allows(offer)


@pytest.mark.parametrize("off",["word","cross","line","target","page2","v2","r2","f2"])
def test_remote_correction_requires_new_version_but_keeps_the_original(off):
    src,base,index,status,live=fixture()
    prior=live.get("u")
    status[:]=[2,{off}]
    assert live.get("u") is None
    assert live.refresh(lambda _:True,guard,limit=2)==("u",)
    page=live.get("u")
    assert page.originals==prior.originals and not page.comparisons and page.version!=prior.version
    assert not page.publication_eligible and not page.retrieval_eligible
    assert "line" not in live.available(guard).positions
    status[:]=[3,{"cross","word"}]
    live.refresh(lambda _:True,guard,limit=2)
    status[:]=[4,{"cross"}]
    assert not live.get("u").comparisons
    status[:]=[5,set()]
    live.refresh(lambda _:True,guard,limit=2)
    assert live.get("u")==prior


@pytest.mark.parametrize("off",["w1","w2","a2","g"])
def test_chunk_changes_do_not_rewrite_citations(off):
    src,base,index,status,live=fixture()
    page=live.get("u")
    status[:]=[2,{off}]
    assert live.get("u") is page and not live.pending
    assert not index.impact([off]).pages and index.impact([off]).routes
    assert not live.available(guard).suggest("正当性",base.scope,"g")


def test_mid_read_change_is_not_accepted_and_recovery_uses_current_holds():
    src,base,index,status,live=fixture()
    status[:]=[2,{"cross"}]
    def change(page):
        status[:]=[3,{"u"}]
        return True
    with pytest.raises(ValueError):
        live.refresh(change,guard,limit=1)
    assert live.get("u") is None
    current=CurrentReadings(index,lambda:tuple(status))
    current.refresh(lambda _:True,guard,limit=2)
    assert not current.get("u") and set(current.available(guard).positions)=={src}
    status[1].clear()
    with pytest.raises(ValueError):
        current.get("u")


def test_explicit_followup_never_touches_the_primary_order_or_accepts_an_expired_result():
    src,base,index,status,live=fixture()
    offer,=base.suggest("正当性",base.scope,"g")
    original=[dict(edition="e",revision="r",asset="f",segments=[dict(page_number=1,start=0,end=9)])]
    copy=deepcopy(original)
    resolver=side.route_documents
    with patch.object(resolver,"resolve",return_value=([offer],[])):
        assert side.supplement(None,live,"g","正当性",guard,original=original)==(offer,)
    assert copy==original
    def change(*args,**kwargs):
        status[:]=[2,{"cross"}]
        return [offer],[]
    with patch.object(resolver,"resolve",side_effect=change),pytest.raises(ValueError):
        side.supplement(None,live,"g","正当性",guard)
    assert copy==original


def test_suppress_only_same_edition_same_revision_full_coverage():
    original=dict(edition="e",rev="v",asset="file",
                  segments=[dict(page_number=2,start=8,end=20),dict(page_number=3,start=0,end=4)])
    ref=dict(edition="e",revision="v",asset="file",segments=original["segments"])
    assert side.included(original,ref)
    for bad in [dict(revision="old"),dict(edition="other"),dict(asset="scan"),
                dict(segments=ref["segments"][:1])]:
        assert not side.included(original,dict(ref,**bad))


def test_draft_is_bound_to_the_actual_note_and_never_a_new_witness():
    from catalog.services.academic_reading import digest
    from catalog.services.academic_notebook import _projection
    from catalog.services.retrieval import reading_draft as drafts
    src,local,_=setup()
    ref=local["positions"][src]["proof"]
    u=dict(state="machine_candidate",edition="e",approval="unreviewed",speaker_verified=False,
           publication_eligible=False,retrieval_eligible=False,question="谁在说话？",
           suggested_voice="未明",scope="",statement="[[另一种观点]]",evidence=[dict(ref=ref,role="supports")])
    u["id"]=digest(u)
    note=_projection("wiki_block",[dict(u,refs=[src])],about=u["id"],edition="e")["id"]
    local["paths"][0].update(unit=u["id"],deps=[note,u["id"],src])
    status=[1,set()]
    live=CurrentReadings(ReadingDependencies(guide([local]),guard),lambda:tuple(status))
    live.refresh(lambda _:True,guard,limit=1)
    with patch.object(drafts,"page_link",return_value="test"):
        draft=drafts.compose(live,u,note,lambda ref:True)
        assert "[[" not in draft.content and note in draft.content and not draft.publication_eligible
        for args in ((u,src),(dict(u,statement="其他意见"),note)):
            with pytest.raises(ValueError):
                drafts.compose(live,*args,lambda ref:True)
        def withdraw(ref):
            status[:]=[2,{src}]
            return True
        with pytest.raises(ValueError):
            drafts.compose(live,u,note,withdraw)


@pytest.mark.parametrize("old,new,expected",[
    ("abcd","ab文cd",(2,2,3)), ("abcd","ad",(1,3,1)),
    ("1234","1一34",(1,2,2)), ("abc","abc\n",(3,3,4)),
    ("前甲中乙后","前丙中丁后",(1,4,4)), ("","修订",(0,0,2)),
])
def test_correction_envelope_is_one_conservative_range(old,new,expected):
    from catalog.services.retrieval.correction_history import Edit,envelope
    e=envelope(old,new)
    assert e==Edit(*expected)
    assert old[:e.start]+new[e.start:e.new_stop]+old[e.old_stop:]==new
    if e.start:
        assert e.classify(0,e.start)=="before"
    if e.old_stop<len(old):
        assert e.classify(e.old_stop,len(old))=="after"
    if e.start<e.old_stop:
        assert e.classify(e.start,e.old_stop)=="intersects"
    with pytest.raises(ValueError):
        envelope(old,old)


def test_current_delivery_does_not_erase_the_earlier_failed_task():
    from catalog.services.retrieval.correction_history import events
    old=SimpleNamespace(pk=1,edition_id="ed",status="superseded",revision=1,document_revision_id="rev")
    previous=SimpleNamespace(catalog_revision=old,status="dead_letter",
        deliveries=SimpleNamespace(values_list=lambda *a:[("rag","failed")]))
    now=SimpleNamespace(status="completed",deliveries=SimpleNamespace(values_list=lambda *a:[("rag","completed")]))
    new=SimpleNamespace(pk=2,edition_id="ed",status="active",revision=2,document_revision_id="rev",
                        knowledge_events=SimpleNamespace(order_by=lambda _: [now]))
    data=events(previous,new)
    assert data["replaced"] and data["same_document"] and not data["automatic_retry"]
    assert data["previous_tasks"]["rag"]=="failed" and data["current"][0]["consumers"]["rag"]=="completed"
    new.edition_id="another"
    with pytest.raises(ValueError):
        events(previous,new)

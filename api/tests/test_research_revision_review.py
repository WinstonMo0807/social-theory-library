"""Owner-only research replay after adoption of a correction on an identical PDF."""
from copy import deepcopy
from uuid import uuid4

import pytest
from django.utils import timezone

from catalog import models as m
from catalog.services.knowledge_sources import digest
from reading import research, research_replay, research_source_review as review
from reading.models import ResearchProject, ResearchTurn
from tests.test_discovery_sessions_v308 import fixture_source


@pytest.fixture
def change(db,reader_user):
    ed,asset,spans,_ = fixture_source(2)
    rev = spans[0].document_revision
    def selection(i,a,b):
        raw = dict(asset_id=str(asset.pk),document_revision_id=str(rev.pk),pdf_page=i,
                   content_hash=digest(spans[i-1].page.text),selection_start=a,selection_end=b)
        return research.compact_reference(research.resolve_reference(raw,reader_user,strict=True))
    old = spans[0].page.text
    changed = selection(1,2,8)
    stable = selection(1,10,13)
    unchanged = selection(2,0,6)
    cross = research.compact_reference(research.resolve_reference(
        {"anchors":[changed,unchanged]},reader_user,strict=True))
    refs = [changed,stable,unchanged,cross]
    project = ResearchProject.objects.create(user=reader_user,data_ciphertext=research.pack({
        "title":"私有问题","selections":refs,"comparison":{"cells":[
            dict(reference_ids=[research.reference_identity(changed)],note="本人旧判断"),
            dict(reference_ids=[research.reference_identity(unchanged)],note="不作推定")]}}))
    turn = ResearchTurn.objects.create(project=project,status="completed",data_ciphertext=research.pack({
        "question":"原问题","scope":{},"selected_refs":refs,"replay_note":"私人笔记"}))
    previous = ed.active_catalog_revision
    previous.status = "superseded"
    previous.save(update_fields=["status"])
    fresh = m.Asset.objects.create(edition=ed,kind="normalized",status="ready",validation_status="valid",
        file="synthetic/revision.pdf",text_revision=1,page_count=2,access_status="public",sha256=asset.sha256)
    now = m.DocumentRevision.objects.create(asset=fresh,revision=1,source_checksum=fresh.sha256,
        text_checksum="e"*64)
    current = m.CatalogPublicationRevision.objects.create(edition=ed,reader_asset=fresh,document_revision=now,
        revision=previous.revision+1,metadata_ready=True,fulltext_ready=True,status="active",
        content_fingerprint=uuid4().hex,snapshot=previous.snapshot)
    ed.active_catalog_revision = current
    ed.save(update_fields=["active_catalog_revision"])
    event = m.KnowledgePublicationEvent.objects.create(event_type="catalog_updated",object_type="edition",
        object_id=ed.pk,catalog_revision=current,idempotency_key=str(uuid4()))
    revised = old[:4]+"新字"+old[5:]
    edit = m.PageTextRevision.objects.create(asset=asset,document_revision=rev,page_index=1,
        revision=1,confirmed=True,request_id=uuid4(),original_text=old,text=revised,
        applied_asset=fresh,applied_at=timezone.now(),publication_event=event)
    for n,text in [(1,revised),(2,spans[1].page.text)]:
        m.Page.objects.create(asset=fresh,index=n,text=text,text_source="native",
            is_text_manual=n==1,manual_text_revision=edit if n==1 else None)
        m.RevisionPage.objects.create(document_revision=now,page_number=n,text=text,
            content_hash=digest(text),text_source="native")
    return ed,asset,previous,fresh,now,project,turn,refs


def test_owner_gets_recheck_without_modifying_selected_evidence_or_export(change,reader_user,reader_client):
    ed,asset,previous,fresh,now,p,t,refs=change
    initial = [(x.revision,bytes(x.data_ciphertext)) for x in (p,t)]
    packet = review.review_turn_sources(reader_user,p.pk,t.pk)
    assert [r["status"] for r in packet["references"]]==["review_revision"]*4
    assert not packet["implies_agreement"] and "私人笔记" not in str(packet)
    parts = [r["parts"] for r in packet["references"]]
    assert [v[0]["impact"] for v in parts] == ["selection_changed","context_changed","page_unchanged","selection_changed"]
    assert parts[-1][-1]["impact"]=="page_unchanged"
    assert all(not s["selection_verified"] and str(fresh.pk) in s["reader_url"] for v in parts for s in v)
    delta=parts[0][0]["difference"]
    assert delta["before"]["range"]==[4,5] and delta["after"]["range"]==[4,6]
    assert "新字" in delta["after"]["excerpt"] and "新字" not in delta["before"]["excerpt"]
    path=f"/api/reading/research-projects/{p.pk}/"
    for url,key in ((path,"selections"),(f"/api/reading/research-turns/{t.pk}/","selected_refs")):
        response=reader_client.get(url,HTTP_X_READER_OWNER=str(reader_user.pk))
        assert response.status_code==200 and "no-store" in response["Cache-Control"]
        entry = response.data["data"][key][0]
        assert entry["source_status"]=="unavailable" and not entry.get("quote")
        assert entry["revision_review"]["parts"]==parts[0]
        if key=="selections":
            cell=response.data["data"]["comparison"]["cells"][0]
            assert cell["note"]=="本人旧判断" and cell["evidence_status"]=="unavailable"
            assert cell["review_reference_ids"]==cell["reference_ids"]
    response=reader_client.get(path+"replay/",{"turn_id":str(t.pk)},HTTP_X_READER_OWNER=str(reader_user.pk))
    assert response.status_code==200
    assert response.data["materials"][3]["revision_review"]["parts"]==parts[3]
    assert response.data["unavailable_count"]==4 and response.data["turn"]["question"]=="原问题"
    assert "revision_review" not in str(reader_client.get(path+"export/").data)
    assert "revision_review" not in str(research.serialize_record(p,reader_user))
    for x in (p,t):
        x.refresh_from_db()
    assert initial == [(x.revision,bytes(x.data_ciphertext)) for x in (p,t)]


@pytest.mark.parametrize("failure",["old_access","current_access","unpublished_history","bad_file","page_drift",
                                    "withdrawn","broken_event","wrong_revision","old_page_drift"])
def test_ineligible_or_changed_sources_release_no_history(change,reader_user,failure):
    ed,asset,previous,fresh,now,p,t,refs=change
    if failure=="old_access":
        m.Asset.objects.filter(pk=asset.pk).update(access_status="private")
    if failure=="current_access":
        m.Asset.objects.filter(pk=fresh.pk).update(access_status="restricted")
    if failure=="unpublished_history":
        m.CatalogPublicationRevision.objects.filter(pk=previous.pk).update(status="withdrawn")
    if failure=="bad_file":
        m.Asset.objects.filter(pk=asset.pk).update(sha256="0"*64)
    if failure=="page_drift":
        m.Page.objects.filter(asset=fresh,index=1).update(text="不一致")
    if failure=="withdrawn":
        m.Edition.objects.filter(pk=ed.pk).update(state="withdrawn")
    if failure=="broken_event":
        m.PageTextRevision.objects.filter(asset=asset).update(publication_event=None)
    if failure=="wrong_revision":
        m.KnowledgePublicationEvent.objects.filter(object_id=ed.pk).update(catalog_revision=previous)
    if failure=="old_page_drift":
        m.Page.objects.filter(asset=asset,index=1).update(text="旧页不一致")
    output=review.review_turn_sources(reader_user,p.pk,t.pk)["references"]
    for n in (0,3):
        assert output[n]==dict(index=n,status="unavailable")
    assert "新字" not in str(research_replay.detail(reader_user,p.pk,t.pk))


@pytest.mark.parametrize("field",["hash","range","order","mix","nested","prose"])
def test_malformed_multiselection_cannot_borrow_a_verified_part(change,reader_user,field):
    ed,asset,previous,fresh,now,p,t,refs=change
    saved=deepcopy(refs[-1])
    if field=="hash":
        saved["content_hash"]="0"*64
    if field=="range":
        saved["anchors"][-1]["selection_end"]=900
    if field=="order":
        saved["anchors"].reverse()
    if field=="mix":
        saved["anchors"][1]["asset_id"]=str(fresh.pk)
    if field=="nested":
        saved["anchors"][1]["anchors"]=[refs[0]]
    if field=="prose":
        saved["anchors"][0]["quote"]="私人伪造的摘录"
    payload=research.unpack(t)
    payload["selected_refs"]=[saved]
    research.save_data(t,payload)
    output=review.review_turn_sources(reader_user,p.pk,t.pk)["references"]
    if field=="prose":
        assert "私人伪造" not in str(output) and output[0]["status"]=="review_revision"
    else:
        assert output==[dict(index=0,status="unavailable")]


@pytest.mark.django_db
def test_comparison_does_not_migrate_when_same_page_is_selected_again(reader_user):
    _,asset,spans,_=fixture_source(1)
    p=research.create_project(reader_user,{"request_id":str(uuid4())})
    raw=dict(asset_id=str(asset.pk),document_revision_id=str(spans[0].document_revision_id),pdf_page=1)
    key=research.reference_identity(raw)
    def select(p):
        return research.change_selection(reader_user,p.pk,dict(
            expected_revision=p.revision,action="add",references=[raw]))
    def save(p,keys):
        return research.save_comparison(reader_user,p.pk,dict(expected_revision=p.revision,dimensions=["界定"],
            cells=[dict(dimension="界定",author="甲",reference_ids=keys,note="保留原判断")]))
    def cell(p):
        return research.serialize_record(p,reader_user)["data"]["comparison"]["cells"][0]
    p=save(select(p),[key])
    assert cell(p)["evidence_status"]=="selected"
    p=research.change_selection(reader_user,p.pk,dict(expected_revision=p.revision,action="remove",reference_id=key))
    m.Page.objects.filter(asset=asset,index=1).update(text="同一页的校订文本")
    p=select(p)
    assert cell(p)["evidence_status"]=="unavailable" and cell(p)["note"]=="保留原判断"
    assert "source_bindings" not in str(cell(p))
    p=save(p,[key])
    assert cell(p)["evidence_status"]=="unavailable"
    p=save(p,[])
    p=save(p,[key])
    assert cell(p)["evidence_status"]=="selected"
    assert "同一页的校订文本" not in str(research.unpack(p))


def test_late_permission_change_suppresses_every_excerpt(change,reader_user,monkeypatch):
    from reading import research_corrections as diff
    ed,asset,_,fresh,_,_,_,refs=change
    interval=diff._interval
    def gated(*args):
        result=interval(*args)
        m.Asset.objects.filter(pk=asset.pk).update(access_status="private")
        return result
    monkeypatch.setattr(diff,"_interval",gated)
    assert not diff.comparisons(reader_user,refs)


def test_other_accounts_cannot_get_comparisons(change,api_client,admin_user):
    project,turn=change[5:7]
    api_client.force_authenticate(admin_user)
    path=f"/api/reading/research-projects/{project.pk}/"
    for url in (path,f"/api/reading/research-turns/{turn.pk}/",path+"replay/?turn_id="+str(turn.pk)):
        response=api_client.get(url,HTTP_X_READER_OWNER=str(admin_user.pk))
        assert response.status_code==404 and "新字" not in str(response.data)


def test_ambiguous_legacy_comparison_does_not_rebind_or_borrow_review(change,reader_user):
    p,refs=change[5],change[7]
    state=research.unpack(p)
    state["removed_selections"]=[{"reference":dict(refs[0],content_hash="1"*64)}]
    p=research.save_data(p,state)
    data=research.serialize_record(p,reader_user)["data"]
    review.detail_reviews(reader_user,p,data)
    assert "revision_review" in data["selections"][0]
    assert "review_reference_ids" not in data["comparison"]["cells"][0]
    assert "source_bindings" not in str(data)
    research.preserve_comparison_sources(state)
    assert list(state["comparison"]["cells"][0]["source_bindings"].values())==[None]


def test_bad_page_cannot_use_cached_integer_page(change,reader_user):
    from reading.research_corrections import comparisons
    ref=change[7][0]
    assert set(comparisons(reader_user,[ref,dict(ref,pdf_page=True),dict(ref,pdf_page=1.0)]))=={0}


@pytest.mark.django_db
@pytest.mark.parametrize("snapshot",[False,True])
def test_replay_distinguishes_revisions_and_rejects_ambiguous_fork(reader_user,snapshot):
    from rest_framework.exceptions import ValidationError
    from tests.test_wiki_revision_change import replace
    _,asset,spans,_=fixture_source(1)
    revision=spans[0].document_revision
    original=spans[0].page.text
    def selected(rev):
        ref=dict(asset_id=str(asset.pk),document_revision_id=str(rev.pk),pdf_page=1)
        return research.compact_reference(research.resolve_reference(ref,reader_user,strict=True))
    def record(rev,text):
        m.RevisionPage.objects.create(document_revision=rev,page_number=1,text=text,
                                      content_hash=digest(text),text_source="native")
    p=research.create_project(reader_user,{"request_id":str(uuid4())})
    def turn(ref,result,parent=None):
        return ResearchTurn.objects.create(project=p,parent=parent,status="completed",
            data_ciphertext=research.pack(dict(question="如何界定",selected_refs=[ref],result_refs=[result])))
    before=selected(revision)
    previous=turn(before,before)
    if snapshot:
        record(revision,original)
    current=replace(revision)
    corrected=original+"新增限定。"
    m.Page.objects.filter(asset=asset,index=1).update(text=corrected)
    record(current,corrected)
    after=selected(current)
    key=research.reference_identity(after)
    assert research.reference_identity(before)==key
    fresh=turn(after,after,previous)
    data=research_replay.detail(reader_user,p.pk,fresh.pk)
    assert data["added_ids"]==[key] and not data["unchanged_ids"]
    assert data["materials"][0]["quote"]==corrected
    assert data["removed"][0]["source_status"]=="unavailable"
    assert ("revision_review" in data["removed"][0])==snapshot
    conflict=turn(before,after,previous)
    with pytest.raises(ValidationError,match="不同修订"):
        research_replay.fork_project(reader_user,p.pk,conflict.pk,dict(expected_project_revision=p.revision,
            expected_revision=conflict.revision,request_id=uuid4(),reference_ids=[key],title="分支",include_notes=False))
    assert ResearchProject.objects.filter(user=reader_user).count()==1

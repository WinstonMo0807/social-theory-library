"""Adjacent and non-adjacent manual corrections. No real identities or books."""
from copy import deepcopy
from uuid import uuid4

import pytest
from django.utils import timezone

from catalog import models as m
from catalog.services.knowledge_sources import digest
from reading import research, research_corrections as review
from tests.test_research_revision_review import change  # noqa: F401


def adopt(ed, number, update, *, broken=False, unrecorded=False):
    old = ed.active_catalog_revision
    old.status = "superseded"
    old.save(update_fields=["status"])
    source = old.reader_asset
    staged = m.Asset.objects.create(edition=ed,kind="normalized",status="ready",validation_status="valid",
        file="synthetic/another.pdf",text_revision=source.text_revision+1,page_count=2,
        access_status="public",sha256=source.sha256)
    rev = m.DocumentRevision.objects.create(asset=staged,revision=1,source_checksum=staged.sha256,
        text_checksum="b"*64)
    new = m.CatalogPublicationRevision.objects.create(edition=ed,reader_asset=staged,document_revision=rev,
        revision=old.revision+1,metadata_ready=True,fulltext_ready=True,status="active",
        content_fingerprint=uuid4().hex,snapshot=old.snapshot)
    ed.active_catalog_revision = new
    ed.save(update_fields=["active_catalog_revision"])
    event = m.KnowledgePublicationEvent.objects.create(event_type="catalog_updated",object_type="edition",
        object_id=ed.pk,catalog_revision=new,idempotency_key=str(uuid4()))
    before = source.pages.get(index=number).text
    edit = m.PageTextRevision.objects.create(asset=source,document_revision=old.document_revision,
        page_index=number,revision=1,confirmed=True,request_id=uuid4(),original_text=before,text=update(before),
        applied_asset=staged,applied_at=timezone.now(),publication_event=event)
    for part in source.pages.all():
        edited=part.index==number
        text=edit.text if edited else "另一项未记录的改动" if unrecorded else part.text
        m.Page.objects.create(asset=staged,index=part.index,text=text,text_source="native",
            is_text_manual=edited or part.is_text_manual,
            manual_text_revision=edit if edited else part.manual_text_revision)
        m.RevisionPage.objects.create(document_revision=rev,page_number=part.index,text=text,
            content_hash="f"*64 if broken and edited else digest(text),text_source="native")
    return edit


def test_multiple_corrections_preserve_selected_positions_and_turn(change,reader_user,reader_client):
    ed,_,_,mid,_,project,turn,refs = change
    saved = deepcopy(refs)
    old = bytes(project.data_ciphertext),bytes(turn.data_ciphertext)
    adopt(ed,2,lambda text:"改"+text[1:])
    last = adopt(ed,1,lambda text:text.replace("新字","修订字"))
    from catalog.services.research.correction_chain import adopted_holds
    source = review._source(refs[0])
    before = adopted_holds(source,["public"],lambda:None)
    assert len(before)==6 and {str(mid.pk),str(source[2]),str(source[3])}<=before
    assert before.isdisjoint({str(ed.pk),str(ed.work_id),str(last.applied_asset_id),
                              str(ed.active_catalog_revision.document_revision_id)})
    updated = review.comparisons(reader_user,refs)
    assert set(updated)==set(range(4))
    a,b=updated[3]["parts"]
    assert a["corrections"]==3 and a["page_corrections"]==2 and b["page_corrections"]==1
    assert a["impact"]==b["impact"]=="selection_changed"
    assert a["prior_range"]==[2,8] and not a["selection_verified"] and "新字" not in str(a)
    assert "修订字" in a["difference"]["after"]["excerpt"]
    assert str(last.applied_asset_id) in a["reader_url"] and str(mid.pk) not in str(updated)
    assert updated[1]["parts"][0]["impact"]=="context_changed"
    path=f"/api/reading/research-projects/{project.pk}/"
    resp=reader_client.get(path,HTTP_X_READER_OWNER=str(reader_user.pk))
    assert resp.status_code==200 and "no-store" in resp["Cache-Control"]
    selection=resp.data["data"]["selections"][3]
    assert selection["revision_review"]==updated[3] and selection["source_status"]=="unavailable"
    assert "revision_review" not in str(reader_client.get(path+"export/").data)
    project.refresh_from_db()
    turn.refresh_from_db()
    assert old==(bytes(project.data_ciphertext),bytes(turn.data_ciphertext)) and refs==saved
    assert research.unpack(turn)["replay_note"]=="私人笔记"


@pytest.mark.parametrize("another_page",[False,True])
def test_reverted_quote_and_unrelated_remaining_edit_need_review(change,reader_user,another_page):
    ed,asset,_,mid,_,project,turn,refs=change
    old=asset.pages.get(index=1).text
    saved=deepcopy(refs)
    ciphertext=(bytes(project.data_ciphertext),bytes(turn.data_ciphertext))
    if another_page:
        adopt(ed,2,lambda text:text+"旁注")
    adopt(ed,1,lambda _:old+"本页另订")
    updates=review.comparisons(reader_user,refs)
    item=updates[0]["parts"][0]
    assert item["impact"]=="page_needs_review"
    assert item["page_corrections"]==2 and item["intersecting_changes"]==0
    assert item["prior_range"]==[2,8] and not item["selection_verified"]
    assert updates[3]["parts"][0]==item
    assert updates[1]["parts"][0]["impact"]=="context_changed"
    assert str(mid.pk) not in str(updates) and "新字" not in str(updates)
    project.refresh_from_db()
    turn.refresh_from_db()
    assert saved==refs and ciphertext==(bytes(project.data_ciphertext),bytes(turn.data_ciphertext))


def test_late_transient_edit_does_not_hide_behind_other_changes(change,reader_user):
    ed,_,_,_,_,_,_,refs=change
    prior=ed.active_catalog_revision.reader_asset.pages.get(index=1).text
    # The first change grew the page by one. Change the other selection only in a later revision.
    adopt(ed,1,lambda text:text[:12]+"中间一版"+text[13:])
    adopt(ed,1,lambda _:prior+"页尾")
    result=review.comparisons(reader_user,refs)
    assert result[0]["parts"][0]["impact"]=="selection_changed"
    assert result[1]["parts"][0]["impact"]=="page_needs_review"
    assert "中间一版" not in str(result)


def test_intermediate_insertions_only_inside_a_selection_prompt_review(change,reader_user):
    ed,_,_,_,_,_,_,refs=change
    prior=ed.active_catalog_revision.reader_asset.pages.get(index=1).text
    adopt(ed,1,lambda text:text[:11]+"界外"+text[11:14]+"界外"+text[14:])
    adopt(ed,1,lambda _:prior+"页尾")
    result=review.comparisons(reader_user,refs)
    assert result[1]["parts"][0]["impact"]=="context_changed"


def test_text_reverted_is_never_treated_as_no_history(change,reader_user):
    ed,asset,_,_,_,_,_,refs=change
    adopt(ed,1,lambda _:asset.pages.get(index=1).text)
    result=review.comparisons(reader_user,refs)
    a,b=result[3]["parts"]
    assert a["impact"]=="page_needs_review" and a["page_corrections"]==2
    assert a["page_changes"]==0 and not a["selection_verified"] and "difference" not in a
    assert b["impact"]=="page_unchanged" and b["page_corrections"]==0


@pytest.mark.parametrize("fault",["old_access","withdrawal","wrong_event","wrong_edition",
    "wrong_source","wrong_pdf","missing_link","broken_snapshot","intermediate_text",
    "unrecorded_edit","wrong_manual_page","late_access","conflicting_adoption"])
def test_intermediate_authority_cannot_be_skipped(change,reader_user,monkeypatch,fault):
    ed,asset,previous,mid,rev,_,_,refs=change
    if fault=="broken_snapshot":
        adopt(ed,1,lambda text:text+"再订",broken=True)
    edit=adopt(ed,2,lambda text:"末"+text[1:],unrecorded=fault=="unrecorded_edit")
    qs=m.PageTextRevision.objects.filter(pk=edit.pk)
    event=m.KnowledgePublicationEvent.objects.filter(pk=edit.publication_event_id)
    if fault=="old_access":
        m.Asset.objects.filter(pk=mid.pk).update(access_status="restricted")
    if fault=="withdrawal":
        m.CatalogPublicationRevision.objects.filter(reader_asset=mid).update(status="withdrawn")
    if fault=="wrong_event":
        event.update(event_type="entity_published")
    if fault=="wrong_edition":
        event.update(object_id=uuid4())
    if fault=="wrong_source":
        qs.update(document_revision=previous.document_revision)
    if fault=="wrong_pdf":
        m.Asset.objects.filter(pk=mid.pk).update(sha256="3"*64)
    if fault=="missing_link":
        qs.update(publication_event=None)
    if fault=="intermediate_text":
        m.Page.objects.filter(asset=mid,index=1).update(text="错误的中间页")
    if fault=="wrong_manual_page":
        m.Page.objects.filter(asset=mid,index=1).update(manual_text_revision=None)
    if fault=="late_access":
        original=review._interval
        def change_access(*args):
            m.Asset.objects.filter(pk=mid.pk).update(access_status="private")
            return original(*args)
        monkeypatch.setattr(review,"_interval",change_access)
    if fault=="conflicting_adoption":
        m.PageTextRevision.objects.create(asset=asset,document_revision=previous.document_revision,
            page_index=2,revision=2,confirmed=True,request_id=uuid4(),original_text=edit.original_text,
            text=edit.text,applied_asset=edit.applied_asset,applied_at=timezone.now(),
            publication_event=edit.publication_event)
    assert not review.comparisons(reader_user,[refs[-1]])
    if fault in ("wrong_manual_page","intermediate_text","wrong_event","wrong_source"):
        assert not review.comparisons(reader_user,[refs[2]])

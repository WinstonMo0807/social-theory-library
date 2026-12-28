"""Audit adopted page corrections. Never snapshot, repair, or replay an event as a read side effect."""
from dataclasses import dataclass

from ..academic_reading import digest, ensure
from ..knowledge_sources import require_revision_access


@dataclass(frozen=True)
class Edit:
    start: int
    old_stop: int
    new_stop: int

    def classify(self, a, b):
        """Old half-open range vs. the smallest single edit envelope, not a new locator."""
        ensure(type(a) is int and type(b) is int and 0<=a<b, "invalid_range")
        if b<=self.start:
            return "before"
        if a>=self.old_stop:
            return "after"
        return "intersects"


def envelope(old,new):
    ensure(type(old) is str and type(new) is str and old!=new, "unchanged")
    start=0
    while start<min(len(old),len(new)) and old[start]==new[start]:
        start+=1
    a,b=len(old),len(new)
    while min(a,b)>start and old[a-1]==new[b-1]:
        a-=1
        b-=1
    return Edit(start,a,b)


def events(event, active):
    """A superseded task can remain in the dead-letter queue after a later release."""
    original=event.catalog_revision
    ensure(original and original.edition_id==active.edition_id and active.status=="active" and
           original.revision<=active.revision and
           (original.pk==active.pk or original.status=="superseded"), "wrong_sequence")
    def deliveries(row):
        return dict(row.deliveries.values_list("consumer","status"))
    latest=list(active.knowledge_events.order_by("-created_at"))
    return dict(previous=event.status,previous_tasks=deliveries(event),
                replaced=original.pk!=active.pk,
                current=[dict(status=e.status,consumers=deliveries(e)) for e in latest],
                same_document=original.document_revision_id==active.document_revision_id,
                automatic_retry=False)


def adopted(row, book, operator, check):
    """Only after opening the current authorized volume. The previous PDF is not served here."""
    from catalog.models import Page,Edition,RevisionPage,DocumentRevision
    from catalog.services.document_intelligence import document_text_checksum
    from common.capabilities import Capability,has_capability

    check()
    if not (operator.is_active and operator.is_authenticated and
            has_capability(operator,Capability.MANAGE_SEARCH_RUNTIME) and
            has_capability(operator,Capability.VIEW_EVIDENCE)):
        raise PermissionError
    src=book.source
    active=Edition.objects.get(pk=src["edition"]).active_catalog_revision
    ensure(active and row.confirmed and not row.review_only and row.applied_at and
           row.publication_event_id and row.document_revision_id and
           str(row.applied_asset_id)==src["asset"]==str(active.reader_asset_id) and
           str(active.document_revision_id)==src["rev"] and active.fulltext_ready and
           row.applied_asset_id!=row.asset_id and row.document_revision.asset_id==row.asset_id and
           str(row.asset.edition_id)==src["edition"] and
           row.asset.sha256==row.applied_asset.sha256==src["asset_hash"], "foreign_edit")
    old=require_revision_access(row.document_revision,operator)
    active_doc=require_revision_access(active.document_revision,operator)
    ensure(isinstance(active_doc,DocumentRevision) and old.pk!=active_doc.pk and
           document_text_checksum(row.asset)==old.text_checksum and
           document_text_checksum(row.applied_asset)==active_doc.text_checksum, "unverified_asset")
    old_page=Page.objects.get(asset_id=row.asset_id,index=row.page_index)
    new_page=Page.objects.get(asset_id=row.applied_asset_id,index=row.page_index)
    n=row.page_index
    ensure(1<=n<=len(book.pages) and new_page.manual_text_revision_id==row.pk
           and new_page.is_text_manual and row.original_text==old_page.text
           and row.text==new_page.text==book.pages[n-1].text, "not_adopted")
    event=events(row.publication_event,active)
    ensure(event["same_document"] and row.publication_event.catalog_revision.reader_asset_id==
           row.applied_asset_id, "unrelated_event")
    snap=RevisionPage.objects.filter(document_revision=old,page_number=n).first()
    if snap:
        ensure(snap.text==row.original_text and digest(snap.text)==snap.content_hash,"old_drift")
    before=Page.objects.filter(asset_id=row.asset_id).order_by("index").values_list("index","text")
    changed=[]
    for i,((position,text),page) in enumerate(zip(before.iterator(chunk_size=32),book.pages,strict=True)):
        if i%64==0:
            check()
        ensure(position==page.number, "page_move")
        if text!=page.text:
            changed.append(position)
    ensure(n in changed,"no_effect")
    delta=envelope(row.original_text,row.text)
    check()
    ensure(Edition.objects.filter(pk=src["edition"],active_catalog_revision=active).exists(),
           "catalogue_changed")
    return dict(event=event, pages=len(book.pages),changed_pages=len(changed),snapshot=bool(snap),
                old_witness=digest([old.pk,old_page.pk,row.pk,n,digest(row.original_text)]),
                current_witness=digest([active_doc.pk,new_page.pk,row.pk,n,digest(row.text)]),
                old_length=len(row.original_text),current_length=len(row.text),
                old_span=delta.old_stop-delta.start,new_span=delta.new_stop-delta.start,
                page=n,reader_history_verified=False)

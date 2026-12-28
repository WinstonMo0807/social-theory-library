"""Read an adopted sequence backwards. Never move an anchor or inherit a decision."""
from dataclasses import dataclass
from uuid import UUID

from django.db.models import F

from catalog import models as m
from ..discovery_sources import source_queryset
from ..knowledge_sources import digest


class Ineligible(Exception):
    pass


def require(value):
    if not value:
        raise Ineligible()


@dataclass(frozen=True)
class Adoption:
    edit: UUID
    page: int
    publication: UUID
    event: UUID
    asset: UUID
    revision: UUID


@dataclass(frozen=True)
class Path:
    active: UUID
    revision: UUID
    asset: UUID
    count: int
    checksum: str
    prior: UUID
    source: tuple
    steps: tuple[Adoption, ...]

    def superseded(self):
        """Authoritative revision and file holds, never an entire work or a shared PDF hash."""
        _, _, asset, revision = self.source
        return frozenset(str(v) for v in (asset,revision,*(s.asset for s in self.steps),
                          *(s.revision for s in self.steps)) if v not in (self.asset,self.revision))


def documents(source, access):
    work, edition, asset, revision = source
    current = source_queryset("edition",access).filter(pk=edition,work_id=work).select_related(
        "active_catalog_revision__reader_asset","active_catalog_revision__document_revision").first()
    require(current)
    active = current.active_catalog_revision
    now = active.reader_asset
    require(active.document_revision_id != revision and now.sha256)
    eligible = m.CatalogPublicationRevision.objects.filter(
        edition_id=edition,reader_asset__edition_id=edition,reader_asset__kind="normalized",
        reader_asset__status="ready",reader_asset__validation_status="valid",
        reader_asset__access_status__in=access,reader_asset__sha256=now.sha256,
        reader_asset__page_count=now.page_count,document_revision__source_checksum=now.sha256,
        fulltext_ready=True,metadata_ready=True).exclude(reader_asset__file="")
    previous = eligible.filter(reader_asset_id=asset,document_revision_id=revision,
        document_revision__asset_id=asset,revision__lt=active.revision,status="superseded"
        ).order_by("-revision").first()
    require(previous)
    steps = []
    target, doc = now.pk, active.document_revision_id
    upper = active.revision+1
    seen = set()
    while target != asset:
        # The normal OCR workflow stages exactly one file per confirmed page.
        # Reject ambiguous branches, even when one would yield a shorter route.
        require(target not in seen)
        seen.add(target)
        rows = list(m.PageTextRevision.objects.filter(applied_asset_id=target,applied_at__isnull=False)
                    .select_related("publication_event").defer("text","original_text","note")[:2])
        require(len(rows)==1)
        row = rows[0]
        event = row.publication_event
        require(row.confirmed and not row.review_only and row.document_revision_id
                and 1<=row.page_index<=now.page_count and event and event.object_type=="edition"
                and event.object_id==edition and event.event_type=="catalog_updated")
        # Metadata re-publication may advance the active number without changing
        # the underlying file. Only the event that adopted this exact revision counts.
        snap = eligible.filter(pk=event.catalog_revision_id,reader_asset_id=target,
            document_revision_id=doc,document_revision__asset_id=target,
            revision__gt=previous.revision,revision__lt=upper,
            status="active" if event.catalog_revision_id==active.pk else "superseded").first()
        require(snap)
        steps.append(Adoption(row.pk,row.page_index,snap.pk,event.pk,target,doc))
        target, doc, upper = row.asset_id, row.document_revision_id, snap.revision
    require(not steps or doc==revision)
    if steps:
        # A selection on an unchanged neighbouring page must not mask a broken
        # adoption. Check both physical pages even when neither was selected.
        ids = {step.edit for step in steps}
        witnessed = m.PageTextRevision.objects.filter(
            pk__in=ids,asset__pages__index=F("page_index"),asset__pages__text=F("original_text"),
            protected_pages__asset_id=F("applied_asset_id"),protected_pages__index=F("page_index"),
            protected_pages__is_text_manual=True,protected_pages__text=F("text")
        ).values_list("pk",flat=True)
        require(set(witnessed)==ids)
    return Path(active.pk,active.document_revision_id,now.pk,now.page_count,now.sha256,
                previous.pk,source,tuple(reversed(steps)))


def page(source, path, number, *, earlier=None):
    """Verify each hop. Optionally collect earlier edit ranges, never intermediate text."""
    _, _, asset, revision = source
    require(source==path.source and type(number) is int and 1<=number<=path.count)
    snapshots = {s.document_revision_id:s for s in m.RevisionPage.objects.filter(page_number=number,
        document_revision_id__in={revision,path.revision,*(step.revision for step in path.steps)})}
    served = {p.asset_id:p for p in m.Page.objects.filter(index=number,
        asset_id__in={asset,*(step.asset for step in path.steps)}).select_related("manual_text_revision")
        .only("asset_id","text","is_text_manual","manual_text_revision__original_text",
              "manual_text_revision__text")}
    require(asset in served and path.revision in snapshots and path.asset in served)
    require(all(digest(s.text)==s.content_hash for s in snapshots.values()))
    require(snapshots[path.revision].text==served[path.asset].text)
    if not path.steps:
        require(revision in snapshots)
        return snapshots[revision].text,snapshots[path.revision].text
    before = prior = served[asset].text
    require(revision not in snapshots or snapshots[revision].text==before)
    for step in path.steps:
        require(step.asset in served)
        current = served[step.asset]
        require(step.revision not in snapshots or snapshots[step.revision].text==current.text)
        if step.page==number:
            edit = current.manual_text_revision
            require(current.is_text_manual and edit and edit.pk==step.edit
                    and edit.original_text==prior and edit.text==current.text)
        else:
            require(prior==current.text)
        prior = current.text
    if earlier is not None and before!=prior:
        from ..retrieval.citation_changes import changes
        # Always use coordinates from the reader's saved edition. Comparing adjacent
        # revisions instead would shift a quote after an insertion on the same page.
        seen = {before,prior}
        for step in path.steps:
            if step.page==number:
                text = served[step.asset].text
                if text not in seen:
                    earlier.update(changes(before,text))
                    seen.add(text)
    return before,prior


def adopted_holds(source, access, check):
    """For an eligible historical citation, verify every edited page before local recomputation."""
    check()
    path = documents(source,access)
    require(path.steps)
    for number in sorted({step.page for step in path.steps}):
        check()
        page(source,path,number)
    check()
    require(path==documents(source,access))
    return path.superseded()

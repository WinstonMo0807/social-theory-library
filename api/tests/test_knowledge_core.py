"""Small source-contract regressions; synthetic text is not business acceptance."""
import pytest
from django.core.exceptions import ValidationError as ModelValidationError
from rest_framework.exceptions import ValidationError
from catalog.models import (Work, Edition, Asset, Page, DocumentRevision, DocumentOutlineRevision,
    DocumentNode, RevisionPage, Entity, Assertion, AssertionParticipant, AssertionSource)
from catalog.services.document_intelligence import document_text_checksum
from catalog.services.knowledge_sources import build_structure, create_anchor, locator, snapshot_revision


@pytest.fixture
def source(db):
    work = Work.objects.create(title="来源契约测试")
    edition = Edition.objects.create(work=work)
    asset = Asset.objects.create(edition=edition, kind="normalized", status="ready", page_count=2)
    Page.objects.create(asset=asset, index=1, text="前言\n\n甲😀乙\n\n第一章 测试\n\n跨页引文前半", normalized_text="p1", text_source="embedded")
    Page.objects.create(asset=asset, index=2, text="跨页引文后半\n\n第二节 范围\n\n原始  文本", normalized_text="p2", text_source="embedded")
    revision = DocumentRevision.objects.create(asset=asset, revision=1, source_checksum="f"*64, text_checksum=document_text_checksum(asset))
    DocumentOutlineRevision.objects.create(asset=asset, document_revision=revision, revision=1, source_checksum="f"*64,
        is_active=True, nodes=[{"id":"a", "title":"前言", "pdf_page":1, "level":1},
            {"id":"b", "title":"第一章 测试", "pdf_page":1, "level":1},
            {"id":"c", "title":"第二节 范围", "pdf_page":2, "level":2}])
    return revision


def test_layout_resume_preserves_bibliography_heading_and_reference_entries(db):
    from catalog.management.commands.parse_document_layout import next_pages
    from catalog.services.document_structure import ADAPTER_VERSION, DOCLING_VERSION, install_structure

    edition = Edition.objects.create(work=Work.objects.create(title="书目范围测试"))
    asset = Asset.objects.create(edition=edition, kind="normalized", page_count=2, status="ready")
    for number, text in enumerate(["参考文献\n条目甲", "条目乙"], start=1):
        Page.objects.create(asset=asset, index=number, text=text, normalized_text=text, text_source="embedded")
    revision = DocumentRevision.objects.create(asset=asset, revision=1, source_checksum="a" * 64,
                                               text_checksum=document_text_checksum(asset))

    def parsed(page, rows):
        return {"schema": ADAPTER_VERSION, "parser_version": DOCLING_VERSION, "source_checksum": revision.source_checksum,
                "pages": [page, page], "heading_hierarchy_enabled": True, "ocr_performed": False,
                "status": "success", "items": [
                    {"ref": f"{page}-{index}", "label": label, "level": 1, "text": text,
                     "prov": [{"page_no": page, "charspan": [0, len(text)]}]}
                    for index, (label, text) in enumerate(rows)]}

    first = install_structure(revision, parsed(1, [("section_header", "参考文献"), ("reference", "条目甲")]))
    assert next_pages(first.coverage["parse_batches"], 2) == [2, 2]
    second = install_structure(revision, parsed(2, [("reference", "条目乙")]))
    assert next_pages(second.coverage["parse_batches"], 2) is None
    header = second.nodes.get(kind="references", title="参考文献")
    assert list(header.segments.order_by("order").values_list("page__page_number", flat=True)) == [1, 2]
    entries = second.nodes.filter(kind="references", source__label="reference")
    assert set(entries.values_list("parent_id", "segments__page__page_number")) == {(header.pk, 1), (header.pk, 2)}


def test_layout_retry_carries_each_original_gap_once_and_replaces_only_covered_pages():
    from catalog.services.document_structure import IMPORTER_VERSION, merge_alignment_gaps
    old = {"ref":"x", "pages":[1], "reason":"missing", "parser_scope":[1, 2]}
    mixed = {"ref":"y", "pages":[2, 3], "reason":"overlap", "parser_scope":[1, 3]}
    no_page = {"ref":"z", "reason":"overlap", "parser_scope":[1, 2]}
    previous = {"parse_batches":[{"importer":"v4"}], "alignment_gaps":[old, old, mixed, no_page, no_page]}
    new = [{"ref":"w", "pages":[3], "reason":"missing"}]
    result = merge_alignment_gaps(previous, new, [3, 4])
    assert len(result) == 4 and old["parser_scope"] == [1, 2]
    assert mixed in result and {**no_page, "legacy_scope_uncertain":True} in result
    current = {"parse_batches":[{"importer":IMPORTER_VERSION}], "alignment_gaps":result}
    assert merge_alignment_gaps(current, new, [3, 4]) == result
    remaining = merge_alignment_gaps(current, [], [1, 3])
    assert remaining == [{**no_page, "legacy_scope_uncertain":True}]


@pytest.mark.django_db
def test_result_heading_matches_immutable_opening_for_leaf_and_merged_window(source):
    from catalog.services.discovery_sessions import public_passages

    structure = build_structure(source)
    chapter = structure.nodes.get(kind="chapter")
    leaf = chapter.children.filter(kind="paragraph").first()
    assert leaf is not None
    def result(node, title):
        return {"node_id": str(node.pk), "document_revision_id": str(source.pk), "section_title": title}
    rows = public_passages([result(leaf, chapter.title), result(chapter, chapter.title),
                            result(leaf, "旧标题"), {**result(chapter, chapter.title), "document_revision_id": "other"}])
    assert [row["section_title_status"] for row in rows] == ["mapped", "mapped", "needs_review", "needs_review"]
    # Simulate a legacy importer that placed an unverified title on an otherwise mapped outline.
    old = DocumentNode.objects.create(structure=structure, document_revision=source, parent=chapter.parent,
                                      kind="chapter", order=structure.nodes.count() + 1, title="旧目录里的另一个章名")
    first = chapter.segments.get(order=0)
    old.segments.create(order=0, page=first.page, start=first.start, end=first.end, content_hash=first.content_hash)
    assert public_passages([result(old, old.title)])[0]["section_title_status"] == "needs_review"


@pytest.mark.django_db
def test_raw_snapshots_cross_page_and_history(source, admin_user):
    structure = build_structure(source)
    assert structure.coverage["mapped_headings"] == 3
    chapter = structure.nodes.get(kind="chapter")
    assert chapter.segments.count() == 2
    pages = list(source.page_snapshots.all())
    text = "跨页引文前半"
    anchor = create_anchor(source, [{"page_number":1,"start":pages[0].text.index(text),"end":len(pages[0].text),"exact":text},
        {"page_number":2,"start":0,"end":6,"exact":"跨页引文后半"}])
    payload = locator(anchor, admin_user, editorial=True)
    assert len(payload["segments"]) == 2
    assert all(s["geometry"] == {} for s in payload["segments"])
    Page.objects.filter(asset=source.asset).update(text="新正文")
    DocumentRevision.objects.filter(pk=source.pk).update(is_active=False)
    assert locator(anchor, admin_user, editorial=True)["exact"] == payload["exact"]
    with pytest.raises(ModelValidationError):
        RevisionPage.objects.filter(pk=pages[0].pk).update(text="禁止覆盖")


@pytest.mark.django_db
def test_codepoint_and_exact_quote(source):
    snapshot_revision(source)
    page = source.page_snapshots.first()
    start = page.text.index("😀")
    anchor = create_anchor(source, [{"page_number":1,"start":start,"end":start+1,"exact":"😀"}])
    assert anchor.segments.get().end - anchor.segments.get().start == 1
    with pytest.raises(ValidationError):
        create_anchor(source, [{"page_number":1,"start":start,"end":start+2,"exact":"😀"}])


@pytest.mark.django_db
def test_unresolved_printed_entries_survive_structure_mapping(source):
    outline = source.asset.outline_revisions.get(is_active=True)
    outline.diagnostics = [
        {"code": "unresolved_contents", "stage": "before_automatic_matching", "entries": [{"title": "already resolved"}]},
        {"code": "unresolved_contents", "entries": [{"title": "Missing chapter", "printed_label": "30", "contents_page": 1}]},
    ]
    outline.save()
    structure = build_structure(source)
    assert structure.coverage["mapped_headings"] == 3
    assert structure.coverage["structure_status"] == "needs_structure_review"
    assert structure.coverage["unmapped_headings"] == [{"title": "Missing chapter", "page": None,
        "contents_page": 1, "printed_label": "30", "reason": "outline_target_unresolved"}]


@pytest.mark.django_db
def test_unrecoverable_history_does_not_read_latest(source):
    source.is_active = False
    source.save()
    with pytest.raises(ValidationError):
        snapshot_revision(source)


@pytest.mark.django_db
def test_same_name_and_source_specific_assertions(source):
    one = Entity.objects.create(kind="person", label="同名")
    two = Entity.objects.create(kind="person", label="同名")
    assert one.pk != two.pk
    for predicate in ["uses", "criticizes"]:
        statement = Assertion.objects.create(text=predicate, predicate=predicate)
        AssertionParticipant.objects.create(assertion=statement, role="subject", entity=one)
        AssertionSource.objects.create(assertion=statement, work=source.asset.edition.work, edition=source.asset.edition,
            document_revision=source)
    assert one.assertion_participations.count() == 2

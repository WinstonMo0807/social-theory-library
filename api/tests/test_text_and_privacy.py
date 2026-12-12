from io import BytesIO

import pytest

from catalog.models import Asset, Edition, Page, PublicationState, Work
from catalog.services.search_geometry import estimate_block_highlights
from catalog.services.text import normalize_search_text, sanitize_unicode
from ingestion.services.extract import ExtractedBlock, ExtractedPage, persist_pages
from ingestion.services.files import materialize_field_file
from ingestion.services.metadata import extract_text_candidates, select_best
from reading.models import Annotation, Bookmark
from tests.v304_helpers import activate_catalog_revision


def test_ocr_text_can_refine_book_metadata_without_using_filename():
    text = """测试社会学著作
作者：测试学者
测试出版社
2026

本书讨论权力、制度与社会理论。
"""
    selected = select_best(extract_text_candidates(text, source="ocr_first_pages"))
    assert selected["title"] == "测试社会学著作"
    assert selected["authors"] == ["测试学者"]
    assert selected["publisher"] == "测试出版社"
    assert selected["publication_year"] == 2026
    assert selected["language"] == "zh-CN"


def test_illegal_pdf_surrogates_are_repaired_before_utf8_persistence():
    damaged = "封面\udcc0\udc80"
    assert sanitize_unicode(damaged) == "封面\ufffd\ufffd"
    assert "\udcc0" not in normalize_search_text(damaged)


def test_pdf_metadata_and_first_pages_repair_invalid_unicode_before_candidates(monkeypatch):
    import fitz
    import json
    from ingestion.services.metadata import extract_local_candidates

    class Pdf:
        metadata = {"title": "强制、资本和欧洲国家\udcc0", "author": "查尔斯·蒂利\udc80"}
        page_count = 1
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def __getitem__(self, index): return self
        def get_text(self, kind): return "原文\udcc0\n"

    monkeypatch.setattr(fitz, "open", lambda path: Pdf())
    candidates, text = extract_local_candidates("damaged-metadata.pdf")
    encoded = json.dumps([candidate.value for candidate in candidates], ensure_ascii=False).encode("utf-8")
    assert "强制、资本和欧洲国家�".encode() in encoded
    assert text == "原文�\n"


@pytest.mark.django_db
def test_persist_pages_repairs_surrogates_without_changing_the_pdf():
    work = Work.objects.create(document_type="book", title="非法 Unicode 测试")
    edition = Edition.objects.create(work=work)
    asset = Asset.objects.create(
        edition=edition,
        kind=Asset.Kind.NORMALIZED,
        file="public/surrogate-test.pdf",
        sha256="e" * 64,
        status=Asset.Status.PROCESSING,
    )
    persist_pages(
        asset,
        [
            ExtractedPage(
                index=1,
                printed_label="1\udc80",
                chapter_title="封面\udcc0\udc80",
                width=100,
                height=200,
                text="封面\udcc0\udc80",
                source=Page.TextSource.EMBEDDED,
                confidence=1,
                blocks=[
                    ExtractedBlock(
                        order=0,
                        text="封面\udcc0\udc80",
                        bbox=[0, 0, 10, 10],
                    )
                ],
            )
        ],
    )
    page = asset.pages.get(index=1)
    assert page.text == "封面\ufffd\ufffd"
    assert page.chapter_title == "封面\ufffd\ufffd"
    assert page.printed_label == "1\ufffd"
    assert page.blocks.get().text == "封面\ufffd\ufffd"


@pytest.mark.django_db
def test_full_reextract_never_deletes_missing_page_reader_identity(reader_user):
    work = Work.objects.create(document_type="book", title="稳定 Page identity")
    edition = Edition.objects.create(work=work)
    asset = Asset.objects.create(
        edition=edition,
        kind=Asset.Kind.NORMALIZED,
        file="public/stable-page.pdf",
        sha256="7" * 64,
        status=Asset.Status.PROCESSING,
    )

    def extracted(index: int, text: str) -> ExtractedPage:
        return ExtractedPage(
            index=index,
            printed_label=str(index),
            chapter_title="",
            width=100,
            height=200,
            text=text,
            source=Page.TextSource.EMBEDDED,
            confidence=1,
            blocks=[ExtractedBlock(order=0, text=text, bbox=[0, 0, 10, 10])],
        )

    persist_pages(asset, [extracted(1, "第一页"), extracted(2, "第二页")])
    missing_page = asset.pages.get(index=2)
    missing_page_id = missing_page.id
    block_id = missing_page.blocks.get().pk
    passage_id = missing_page.passages.get().pk
    Annotation.objects.create(
        user=reader_user,
        asset=asset,
        page=missing_page,
        kind=Annotation.Kind.HIGHLIGHT,
        selector={"start": 0, "end": 3},
        quote="第二页",
        asset_sha256=asset.sha256,
    )
    Bookmark.objects.create(user=reader_user, asset=asset, page=missing_page)

    persist_pages(asset, [extracted(1, "第一页重新抽取")], replace_missing=True)

    missing_page.refresh_from_db()
    assert missing_page.id == missing_page_id
    assert missing_page.text == "第二页"
    assert missing_page.normalized_text == "第二页"
    assert missing_page.text_source == Page.TextSource.EMBEDDED
    assert missing_page.blocks.get().pk == block_id
    assert missing_page.passages.get().pk == passage_id
    assert Annotation.objects.filter(page_id=missing_page_id).exists()
    assert Bookmark.objects.filter(page_id=missing_page_id).exists()


def test_ocr_search_highlight_is_narrower_than_the_paragraph_block():
    block_bbox = [100, 100, 500, 500]
    text = (
        "社会理论讨论权力、身份、制度与公共生活。" * 35
        + "需要精确定位的测试概念"
        + "社会结构会影响知识生产。" * 25
    )
    rectangles = estimate_block_highlights(text, block_bbox, "测试概念")
    assert rectangles
    assert all(rectangle[2] - rectangle[0] < 400 for rectangle in rectangles)
    assert all(rectangle[3] - rectangle[1] < 100 for rectangle in rectangles)


def test_remote_intake_file_is_materialized_and_removed():
    class RemoteFieldFile:
        name = "private-intake/example.pdf"

        @property
        def path(self):
            raise NotImplementedError

        def open(self, mode):
            assert mode == "rb"
            return BytesIO(b"%PDF-1.4\nremote")

    path, cleanup = materialize_field_file(RemoteFieldFile())
    try:
        assert path.read_bytes() == b"%PDF-1.4\nremote"
    finally:
        assert cleanup is not None
        cleanup()
    assert not path.exists()


@pytest.mark.django_db
def test_clean_copy_repairs_line_breaks_and_hyphenation(reader_client):
    response = reader_client.post(
        "/api/catalog/clean-copy/",
        {"text": "Power is exer-\ncised through rela-\ntions.\n\n权力通过\n关系运作。"},
        format="json",
    )
    assert response.status_code == 200
    assert response.data["text"] == "Power is exercised through relations.\n\n权力通过关系运作。"
    assert "<p>" in response.data["html"]


@pytest.mark.django_db
def test_clean_copy_repairs_common_unicode_encoding_damage(reader_client):
    response = reader_client.post(
        "/api/catalog/clean-copy/",
        {"text": "FranÃ§ois said: â€œpowerâ€\u009d."},
        format="json",
    )
    assert response.status_code == 200
    assert "François" in response.data["text"]
    assert "Ã" not in response.data["text"]


@pytest.mark.django_db
def test_page_citation_resolves_pdf_page_to_printed_label(api_client):
    work = Work.objects.create(document_type="book", title="页码映射测试")
    edition = Edition.objects.create(
        work=work,
        state=PublicationState.PUBLISHED,
        public_slug="citation-page-map",
        publication_year=2026,
        publisher="测试出版社",
    )
    asset = Asset.objects.create(
        edition=edition,
        kind=Asset.Kind.NORMALIZED,
        file="public/citation-page-map.pdf",
        sha256="c" * 64,
        status=Asset.Status.READY,
        page_count=8,
    )
    Page.objects.create(
        asset=asset,
        index=6,
        printed_label="37",
        text_source=Page.TextSource.EMBEDDED,
    )
    activate_catalog_revision(edition, reader_asset=asset)

    response = api_client.get(
        f"/api/catalog/editions/{edition.id}/citations/",
        {"pdf_page": 6},
    )

    assert response.status_code == 200
    assert response.data["page"] == {
        "pdf_page": 6,
        "printed_label": "37",
        "citation_label": "37",
        "source": "pdf-label",
    }
    assert "37" in response.data["gbt7714-2025"]
    assert "：6" not in response.data["gbt7714-2025"]


@pytest.mark.django_db
def test_hex_encoded_pdf_page_label_is_decoded_everywhere(reader_client):
    work = Work.objects.create(document_type="book", title="十六进制页码测试")
    edition = Edition.objects.create(
        work=work,
        state=PublicationState.PUBLISHED,
        public_slug="hex-page-label",
        publication_year=2026,
    )
    asset = Asset.objects.create(
        edition=edition,
        kind=Asset.Kind.NORMALIZED,
        file="public/hex-page-label.pdf",
        sha256="d" * 64,
        status=Asset.Status.READY,
        page_count=12,
    )
    Page.objects.create(
        asset=asset,
        index=10,
        printed_label="<FEFF00310030>",
        text_source=Page.TextSource.EMBEDDED,
    )
    activate_catalog_revision(edition, reader_asset=asset)

    page_response = reader_client.get(f"/api/catalog/assets/{asset.id}/pages/10/")
    citation_response = reader_client.get(
        f"/api/catalog/editions/{edition.id}/citations/",
        {"pdf_page": 10},
    )

    assert page_response.status_code == 200
    assert page_response.data["printed_label"] == "10"
    assert citation_response.status_code == 200
    assert citation_response.data["page"]["printed_label"] == "10"
    assert "<FEFF" not in citation_response.data["gbt7714-2025"]


@pytest.mark.django_db
def test_private_annotation_body_is_only_returned_to_owner(api_client, reader_user, admin_user, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    work = Work.objects.create(document_type="book", title="隐私测试", normalized_title="隐私测试")
    edition = Edition.objects.create(work=work, state=PublicationState.PUBLISHED, public_slug="privacy-test")
    asset = Asset.objects.create(
        edition=edition,
        kind=Asset.Kind.NORMALIZED,
        file="assets/test.pdf",
        sha256="a" * 64,
        status=Asset.Status.READY,
        validation_status=Asset.ValidationStatus.VALID,
        page_count=1,
    )
    page = Page.objects.create(
        asset=asset,
        index=1,
        text_source=Page.TextSource.EMBEDDED,
        text="test",
        normalized_text="test",
    )
    activate_catalog_revision(edition, reader_asset=asset)
    api_client.force_authenticate(reader_user)
    create_response = api_client.post(
        "/api/reading/annotations/",
        {
            "asset": str(asset.id),
            "page": str(page.id),
            "kind": "note",
            "selector": {"start": 0, "end": 4},
            "quote": "test",
            "body": "这是私人笔记",
            "color": "yellow",
        },
        format="json",
    )
    assert create_response.status_code == 201, create_response.data
    annotation = Annotation.objects.get()
    assert b"\xe8\xbf\x99\xe6\x98\xaf" not in bytes(annotation.body_ciphertext)
    assert create_response.data["body_text"] == "这是私人笔记"

    api_client.force_authenticate(admin_user)
    list_response = api_client.get("/api/reading/annotations/")
    assert list_response.status_code == 200
    assert list_response.data["results"] == []

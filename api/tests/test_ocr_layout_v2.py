from io import StringIO
from unittest.mock import patch

import fitz
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from catalog.models import Page, PublicationState
from ingestion.models import AuditEvent, UploadItem, UploadBatch
from ingestion.services.extract import (
    ExtractedBlock, ExtractedPage, OCRTextRegression, _passage_chunks, extract_ocr_page_batch, persist_page_batch,
)
from ingestion.services.ocr_layout import arrange_ocr_blocks
from ingestion.services.processing import create_ocr_job
from .test_resilient_publication_v260 import create_item_with_files


def spread():
    return [ExtractedBlock(i, f"{side}{row}", [x, y, x+400, y+18])
            for i, (side, row, x, y) in enumerate(
                (side, row, x, row*32 + offset)
                for row in (1, 3, 2, 4)
                for side, x, offset in (("右", 540, 0), ("左", 65, 3))
            )]


def test_ocr_provider_to_two_independent_passage_ranges(tmp_path):
    src = tmp_path / "p.pdf"
    with fitz.open() as doc:
        doc.new_page(width=1000, height=760)
        doc.save(src)
    raw = {"index": 1, "width": 1000, "height": 760, "blocks": [vars(b) for b in spread()]}
    with patch("ingestion.services.extract.parse_pdf_pages_with_ocr", return_value=({"pages": [raw]}, "test")):
        pages, _ = extract_ocr_page_batch(src, [1])
    p = pages[0]
    assert p.ocr_metadata["layout"] == "spread"
    assert [b.text for b in p.blocks] == ["左1", "左2", "左3", "左4", "右1", "右2", "右3", "右4"]
    assert [b.order for b in p.blocks] == list(range(8))
    chunks = list(_passage_chunks(p.blocks, p.text))
    assert len(chunks) == 2 and chunks[0][4][2] < chunks[1][4][0]
    for _, text, start, end, _ in chunks:
        assert text == p.text[start:end]


@pytest.mark.parametrize("case", ["portrait", "spine", "wraparound", "one-side", "bad", "narrow-gap"])
def test_no_split_from_aspect_ratio_alone(case):
    blocks = spread()
    if case == "spine":
        blocks.append(ExtractedBlock(8, "横跨正文", [135, 200, 800, 218]))
    if case == "wraparound":
        blocks.append(ExtractedBlock(8, "书脊", [493, 200, 514, 415]))
    if case == "bad":
        blocks[0].bbox = []
    if case == "one-side":
        blocks = [b for b in blocks if b.text.startswith("右")]
    if case == "narrow-gap":
        for b in blocks:
            if b.text.startswith("右"):
                b.bbox[0] = 468
    initial = [b.text for b in blocks]
    assert arrange_ocr_blocks(blocks, 1000, 1250 if case == "portrait" else 760) == "original"
    assert initial == [b.text for b in blocks]


def test_sparse_plates_and_facing_heads():
    blocks = [ExtractedBlock(i, str(i), [x, y, x+120, y+15])
              for i, (x,y) in enumerate([(830,35),(60,40),(540,90),(70,94),(710,530),(210,640)])]
    assert arrange_ocr_blocks(blocks, 1000, 760) == "spread"
    assert [b.text for b in blocks] == ["1","3","5","0","2","4"]


def test_rotated_map_on_left_does_not_swallow_the_right_hand_body():
    blocks = [ExtractedBlock(i, f"地区{i}", [x, i*30, x+35, i*30+18])
              for i, x in enumerate([60, 160, 115, 305, 268, 360] * 3, 1)]
    blocks.append(ExtractedBlock(19, "地图说明", [468, 220, 489, 520]))
    blocks.extend(ExtractedBlock(i, f"右页正文第{i}行", [546, i*30, 945, i*30+19]) for i in range(1, 20))
    assert arrange_ocr_blocks(blocks, 1000, 760) == "spread"
    assert all(b.block_type == ("paragraph" if b.column else "figure_label") for b in blocks)
    chunks = list(_passage_chunks(blocks, "\n\n".join(b.text for b in blocks)))
    assert len(chunks) == 1 and chunks[0][1].startswith("右页正文")


def test_grid_and_map_labels_do_not_create_prose():
    grid = [ExtractedBlock(i, str(i), [x,y,x+52,y+20])
            for i, (x,y) in enumerate((x, y) for y in range(30,175,40) for x in (50,270,610,810))]
    labels = [ExtractedBlock(i, str(i), [i*41, i*55, i*41+47, i*55+25], confidence=.75)
              for i in range(18)]
    for blocks, kind in [(grid, "table_cell"), (labels, "figure_label")]:
        before = "\n\n".join(b.text for b in blocks)
        assert arrange_ocr_blocks(blocks, 1000, 760 if blocks is grid else 1200) == kind
        assert not list(_passage_chunks(blocks, before))
        assert before == "\n\n".join(b.text for b in blocks)


def page_data(blocks, source=Page.TextSource.OCR):
    return ExtractedPage(index=1, printed_label="14", chapter_title="", width=1000, height=760,
                         text="\n\n".join(b.text for b in blocks), source=source, confidence=.98, blocks=blocks)


@pytest.mark.django_db
def test_paused_upload_reflow_preserves_ids_labels_and_is_idempotent(settings, tmp_path, admin_user):
    _, ed, original, asset = create_item_with_files(settings, tmp_path)
    ed.state = PublicationState.DRAFT
    ed.save()
    batch = UploadBatch.objects.create(created_by=admin_user, expected_count=1)
    item = UploadItem.objects.create(batch=batch, source_filename="p.pdf", edition=ed, asset=original,
                                     status=UploadItem.Status.READY, sha256=original.sha256)
    job = create_ocr_job(asset, upload_item=item)
    persist_page_batch(asset, [page_data(spread())])
    page = asset.pages.get()
    def run(**kwargs):
        call_command("reflow_pending_ocr", job=str(job.pk), sha256=asset.sha256, stdout=StringIO(), **kwargs)
    run()
    with pytest.raises(CommandError):
        run(apply=True)
    job.status = "paused"
    job.save()
    page.is_text_manual = True
    page.save()
    run(apply=True)
    page.refresh_from_db()
    assert page.text.startswith("右1")
    page.is_text_manual = False
    page.save()
    run(apply=True)
    run(apply=True)
    page.refresh_from_db()
    job.refresh_from_db()
    assert page.text.startswith("左1") and page.printed_label == "14" and page.passages.count() == 2
    assert job.status == "paused" and job.stats["page_models"]["1"]["layout"] == "spread"
    assert AuditEvent.objects.filter(action="ocr.reflow", object_id=str(job.pk)).count() == 1
    ed.state = PublicationState.PUBLISHED
    ed.save()
    with pytest.raises(CommandError):
        run(apply=True)


@pytest.mark.django_db
def test_regression_guard_only_allows_replacing_demonstrably_damaged_text(settings, tmp_path):
    _, _, _, asset = create_item_with_files(settings, tmp_path)
    persist_page_batch(asset, [page_data([ExtractedBlock(0, "A" * 90, [])], Page.TextSource.EMBEDDED)])
    updated = page_data([ExtractedBlock(0, "标题", [])])
    with pytest.raises(OCRTextRegression):
        persist_page_batch(asset, [updated])
    updated.raster_coverage = 1
    persist_page_batch(asset, [updated])
    assert asset.pages.get().text == "标题"

from dataclasses import replace
from pathlib import Path

import pytest
from catalog.services.research import edition_labels as labels
from tests.test_academic_reading import guard, volume


def record():
    return dict(item=dict(work="w", edition="e", asset="a", rev="r"),
                work=dict(id="w", title="一书"), edition=dict(id="e", version_label="下卷",
                publisher="甲社", publication_year=2003),
                doc=dict(asset_id="a", document_revision_id="r", asset_sha256="H", text_checksum="T"),
                contributors=[dict(role="author", name="甲"), dict(role="subject", name="乙"),
                              dict(role="translator", name="丙", scope=dict(kind="chapter")),
                              dict(role="translator", name="丁", scope=dict(kind="edition"))],
                sha="H", checksum="T")


def test_use_only_published_whole_book_roles_and_show_volume_difference():
    data=record()
    lower=labels.describe(**data)
    data["edition"]["version_label"]="上卷"
    upper=labels.describe(**data)
    assert lower["credits"]=="甲（著）、丁（译）"
    assert lower["caption"]!=upper["caption"] and lower["title"]==upper["title"]=="一书"
    assert all(x in lower["caption"] for x in ("下卷","甲社","2003"))


@pytest.mark.parametrize("part,field", [("work","id"), ("edition","id"), ("doc","asset_id"),
                        ("doc","document_revision_id"), ("doc","text_checksum"), ("doc","asset_sha256")])
def test_never_borrow_another_publication(part,field):
    data=record()
    data[part][field]="other"
    with pytest.raises(ValueError,match="wrong_publication"):
        labels.describe(**data)


@pytest.mark.parametrize("source", ["file_index","unknown","arbitrary","manual","embedded_text","pdf_page_labels"])
def test_no_fallback_number_without_fixed_label(source):
    page=replace(volume("first").pages[0],label="")
    assert labels.annotations(page,{1:("1",source,False)})==dict(currentSource="",suggested="")


def test_current_labels_never_overwrite_fixed_text_or_move_other_page(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import work_trace_desk as trace
    from catalog.services.academic_reading import Volume
    base=volume("one","two","three","four","five")
    book=Volume(base.source,[replace(p,label="") if p.number in (1,2,3) else p for p in base.pages],[])
    rows={1:("11","ocr",False), 2:("11","sequence",False), 3:("11","ocr",True),
          4:("11","pdf_page_labels",False), 5:("11","ocr",False)}
    assert [(k,p.number) for k,p in trace.trace(book,"",["11"],guard,rows)]==[
        ("label",4),("suggestion",1),("suggestion",2)]
    assert labels.annotations(book.pages[3],rows)==dict(currentSource="PDF PageLabels",suggested="")
    assert labels.annotations(book.pages[4],rows)==dict(currentSource="",suggested="")
    assert book.pages[0].label=="" and book.pages[4].label=="12"
    assert [(k,p.number) for k,p in trace.trace(book,"",["11"],guard,None)]==[("label",4)]


def test_no_staff_access_does_not_query_working_page_table(monkeypatch):
    monkeypatch.setattr(labels,"has_capability",lambda *_:False)
    assert labels.page_map(object(),{},guard) is None

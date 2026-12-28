from pathlib import Path
from types import SimpleNamespace

import pytest

from .test_academic_reading import volume


@pytest.fixture
def case(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from books import physical_refresh as audit
    book = volume("方法必须", "有证据。")
    ref = book.evidence([(1,2,4),(2,0,3)])
    page = book.pages[0]
    snap = SimpleNamespace(page_number=page.number, pk=page.key, text=page.text, document_revision_id="rev",
                           content_hash=page.checksum, text_source="ocr", blocks=[1], geometry={"width":1})
    row = dict(ref=ref["id"], part=0, page_id="1", snapshot=book.snapshot, page=1, semantic_acceptance=None,
               visual_confirmation=False, state="exact", start=0, end=2, boxes=[[0,0,.1,.1]])
    return audit, book, ref, snap, row


def test_scan_rebind_fetches_only_the_matching_receipt(case):
    from books import scan_excerpts as scan
    audit,book,ref,snap,row = case
    files = ["assets","route"]
    token = audit.identity(book,ref,0,snap,files,"rule")
    memo = dict(token=token,row=row)
    stamp = scan.key(memo)
    data = dict(rule="rule",pointers={token:stamp,"other":"unrelated"})
    def fetch(k):
        assert k==stamp
        return memo
    assert scan.segment(book,ref,0,snap,files,data,fetch)==row
    with pytest.raises(ValueError,match="wrong_current_locator"):
        scan.segment(book,ref,0,snap,files,data,lambda _:dict(memo,row=dict(row,start=1)))
    with pytest.raises(ValueError,match="missing_current_locator"):
        scan.segment(book,ref,0,snap,["assets","new-route"],data,fetch)
    snap.geometry["width"] += 1
    with pytest.raises(ValueError,match="missing_current_locator"):
        scan.segment(book,ref,0,snap,files,data,fetch)


@pytest.mark.parametrize("fault",["old","index","version","source","approved","published","page","image","body"])
def test_cache_cannot_change_source_or_assume_approval(case,fault):
    from books import scan_excerpts as scan
    observed = dict(result={"approved":False})
    data = dict(version="v",index="i",source="s",approved=False,published=False,
                pages={"page":["tag",scan.key(observed)]})
    status = dict(checkpoint="head",source="s",state="image_comparison")
    def lookup():
        pages = scan.previous_pages("head",status,lambda _:data,"v","i")
        return scan.cached_image(pages,"page","tag",lambda tag,stamp:observed)
    assert lookup()==observed
    if fault=="old":
        status["checkpoint"]="new"
    elif fault=="page":
        data["pages"].clear()
    elif fault=="image":
        data["pages"]["page"][0]="unrelated"
    elif fault=="body":
        observed["result"]["approved"]=True
    else:
        data[fault]=True
    with pytest.raises(ValueError):
        lookup()


@pytest.mark.parametrize("field", ["page_number","pk","document_revision_id","text","content_hash"])
def test_rebind_each_live_segment(case, field):
    audit, book, ref, snap, _ = case
    key = audit.identity(book, ref, 0, snap, ["file"], "rule")
    snap.blocks.append(2)
    assert audit.identity(book, ref, 0, snap, ["file"], "rule") != key
    snap.blocks.pop()
    assert audit.identity(book, ref, 0, snap, ["other"], "rule") != key
    assert audit.identity(book, ref, 0, snap, ["file"], "other") != key
    setattr(snap, field, "wrong")
    with pytest.raises(ValueError):
        audit.identity(book, ref, 0, snap, ["file"], "rule")


@pytest.mark.parametrize("delta", [dict(part=1), dict(snapshot="other"), dict(page_id="2"), dict(end=1),
                                    dict(semantic_acceptance=True), dict(visual_confirmation=True),
                                    dict(boxes=[[0,0,.9,1.2]])])
def test_reject_changed_proof(case, delta):
    audit, book, ref, _, row = case
    assert audit.validate(book, ref, 0, row) == "layer"
    with pytest.raises(ValueError):
        audit.validate(book, ref, 0, dict(row, **delta))


def test_do_not_certify_ocr_or_partial_locations(case):
    audit, book, ref, _, row = case
    scan = dict(row, state="block_hint", source="ocr", blocks=[1], character_positions=False)
    assert audit.validate(book, ref, 0, scan) == "scan"
    assert audit.validate(book, ref, 0, dict(scan, state="text")) == "pending"
    with pytest.raises(ValueError):
        audit.validate(book, ref, 0, dict(scan, character_positions=True))


def assets():
    def row(pk, parent, version):
        return SimpleNamespace(pk=pk,source_asset_id=parent,edition_id="ed",version=version,
                               kind="original" if pk=="pdf" else "normalized",status="ready",
                               is_current=pk in ("new","pdf"),sha256="sha",page_count=4,byte_size=42,
                               access_status="registered")
    return {a.pk:a for a in (row("new","old",3),row("old","first",2),row("first","pdf",1),
                              row("pdf",None,1))}


def test_links_through_superseded_assets_only_for_provenance(case):
    audit = case[0]
    data = assets()
    calls = []
    original,stamp,depth = audit.original(data["new"],data.get,{"old"},lambda:calls.append(1))
    assert original is data["pdf"] and depth==2 and len(calls)==4
    data["new"].source_asset_id = "pdf"
    direct,other,depth = audit.original(data["new"],data.get,set(),lambda:None)
    assert direct is original and depth==0 and other!=stamp


@pytest.mark.parametrize(("which","field","value"),[
    ("old","source_asset_id","new"),("first","source_asset_id","old"),
    ("old","source_asset_id","missing"),("new","source_asset_id",None),
    ("old","edition_id","other"),("pdf","edition_id","other"),("pdf","is_current",False),
    ("old","is_current",True),("new","is_current",False),("first","version",2),
    ("old","status","withdrawn"),("pdf","status","failed"),("first","kind","ocr_pdf"),
    ("first","byte_size",32),("old","sha256","changed"),("pdf","page_count",5),
    ("old","access_status","private"),("pdf","source_asset_id","new")])
def test_refuse_missing_or_divergent_lineage(case,which,field,value):
    data = assets()
    setattr(data[which],field,value)
    with pytest.raises(ValueError):
        case[0].original(data["new"],data.get,set(),lambda:None)


@pytest.mark.parametrize("off",["new","pdf"])
def test_no_lookup_by_identical_bytes_after_withdrawal(case,off):
    data = assets()
    with pytest.raises(ValueError):
        case[0].original(data["new"],data.get,{off},lambda:None)

from copy import deepcopy
from types import SimpleNamespace

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research.scan_worklist import ScanWorklist


def sample(n=1,mid="sentence",part=0):
    snap = SimpleNamespace(pk=f"p{n}",page_number=n,text_source="ocr",blocks=[{"id":"a"},{"id":"b"}],
                           geometry={"scale":2},content_hash="current",document_revision_id="r")
    row = dict(page_id=snap.pk,ref=mid,snapshot="volume",part=part,state="block_hint",page=n,
               blocks=deepcopy(snap.blocks),source="ocr",block_digest=digest(snap.blocks),
               geometry=digest(snap.geometry),visual_confirmation=False,character_positions=False,
               semantic_acceptance=None)
    image = dict(snapshot="volume",page=snap.pk,content="current",layout=digest([snap.blocks,snap.geometry]),
                 states={"a":"same","b":"different"},approved=False,visual_review=None)
    return row,snap,image


def test_one_block_preserves_nonidentical_interpretations_and_no_auto_acceptance():
    work = ScanWorklist()
    work.add(*sample())
    for uid,role in (("draft","supports"),("dispute","opposes")):
        work.cite(uid,role,"quotation","sentence",[[0,"scan",["b"]]])
    item, = work.export()
    assert item["visual_review"] is item["academic_acceptance"] is None
    assert item["blocks"]["a"]["uses"]==[]
    assert item["blocks"]["b"]["uses"]==[
        ["dispute","opposes","quotation","sentence"],["draft","supports","quotation","sentence"]]
    stats = work.counts()
    assert stats["multi_role_excerpts"]==stats["cited_blocks"]==stats["shared_blocks"]==1
    assert stats["cited_states"]=={"different":1}
    assert stats["block_uses"]==stats["uses"]==2


def test_one_quote_reuses_a_block_id_across_pages_but_no_status_transfers():
    work = ScanWorklist()
    a,b,_ = sample(n=2,part=1)
    work.add(a,b,None)
    work.add(*sample())
    work.cite("draft","qualifies","excerpt","sentence",[[0,"scan",["a"]],[1,"scan",["a","b"]]])
    stats = work.counts()
    assert stats["sentences"]==stats["excerpts"]==stats["uses"]==1
    assert stats["pages"]==2 and stats["cited_blocks"]==stats["block_uses"]==3
    assert stats["cited_states"]=={"same":1,"unchecked":2}
    assert [page["number"] for page in work.export()]==[1,2]


def test_keep_uncited_and_multiple_sentences_in_same_block():
    work = ScanWorklist()
    work.add(*sample())
    work.add(*sample(mid="second"))
    work.cite("draft","supports","excerpt","sentence",[[0,"scan",["b"]]])
    page, = work.export()
    assert len(page["blocks"])==2 and len(page["blocks"]["a"]["parents"])==2
    assert work.counts()["sentences"]==2 and work.counts()["cited_blocks"]==1


@pytest.mark.parametrize("field,value",[("approved",True),("visual_review","ok"),("page","else"),
    ("layout","old"),("content","old"),("snapshot","old"),("states",{"b":"same"}),
    ("states",{"a":"same","b":"correct"})])
def test_wrong_or_accepted_witness_cannot_be_used(field,value):
    row,snap,seen = sample()
    seen[field]=value
    with pytest.raises(ValueError,match="wrong_witness"):
        ScanWorklist().add(row,snap,seen)


@pytest.mark.parametrize("payload",[[[0,"scan",["c"]]],[[0,"scan",["a","a"]]],
                                     [[0,"layer",[1,4]]],[[1,"scan",["b"]]],[]])
def test_wrong_role_binding_or_block_fails_before_creating_uses(payload):
    work = ScanWorklist()
    work.add(*sample())
    with pytest.raises(ValueError):
        work.cite("draft","supports","quote","sentence",payload)
    assert work.counts()["uses"]==0


def test_changed_revision_or_scan_status_on_shared_page_rejected():
    work = ScanWorklist()
    work.add(*sample())
    row,snap,image = sample(mid="extra")
    with pytest.raises(ValueError,match="conflicting_page"):
        work.add(row,snap,None)
    snap.document_revision_id="revised"
    with pytest.raises(ValueError,match="conflicting_page"):
        work.add(row,snap,image)


def test_priority_recheck_does_not_credit_another_quote_on_same_page():
    work = ScanWorklist()
    work.add(*sample())
    work.add(*sample(mid="later"))
    work.cite("draft","supports","excerpt","sentence",[[0,"scan",["b"]]])
    work.cite("second","opposes","other","later",[[0,"scan",["a","b"]]])
    report = dict(cases={"sentence":{}},all_states={"same":1,"different":1},
                  selected_states={"different":1},counts={"selected":1})
    assert work.verify_priority(report)==dict(scan_uses=1,blocks=2,cited_blocks=1)
    counts = work.counts()
    assert counts["prior_pages"]==counts["cited_pages"]==1
    assert counts["multi_role_blocks"]==1 and counts["multi_role_excerpts"]==0
    with pytest.raises(ValueError,match="changed_priority"):
        work.verify_priority(dict(report,selected_states={"same":1}))
    work.export()[0]["blocks"]["a"]["parents"].clear()
    assert work.verify_priority(report)["scan_uses"]==1


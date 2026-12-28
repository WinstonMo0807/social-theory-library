from copy import deepcopy

import pytest

from catalog.services.retrieval import correction_impact as ci, page_witness as pw, edition_proofs as ep
from .test_academic_reading import guard
from .test_edition_proofs import sample


def setup_impact(*off):
    book,rows,plan,locs = sample()
    receipt = ep.compile_book(book,plan,rows,guard)
    view = pw.PageProjection(receipt,rows,book,locs,guard,withdrawn=off)
    impact = ci.CorrectionImpact(book,view,receipt["anchors"],guard)
    return book,view,impact,receipt


def test_earlier_part_of_anchor_is_not_an_exact_overlap():
    b,v,index,_ = setup_impact()
    uid, = v.backlinks("a")
    before = index.inspect(b.evidence([(1,0,5)]))
    assert not before["overlap"] and before["recheck"]==before["page"]==[uid]
    cross = b.evidence([(1,5,9),(2,0,2)])
    inside = index.inspect(cross)
    assert inside["direct"]==[uid] and "context" in inside["roles"]
    assert index.summary(cross,uid)==dict(own=1,related=0,literal=1,recheck=1,page=1)
    with pytest.raises(ValueError):
        index.summary(cross,"wrong")
    with pytest.raises(ValueError):
        index.inspect(dict(cross,revision="replaced"))


def test_hidden_ranges_and_prior_anchor_versions_fail_closed():
    b,v,index,record = setup_impact()
    ref = b.evidence([(2,1,3)])
    assert index.inspect(ref)["overlap"]
    for key in ["a","rev","w","scope",b.pages[1].key]:
        after=setup_impact(key)[2].inspect(ref)
        assert not any(after[k] for k in ("direct","via","anchors","references","page","recheck"))
    broken=deepcopy(record["anchors"])
    broken["a"][3]="old"
    with pytest.raises(ValueError):
        ci.CorrectionImpact(b,v,broken,guard)
    def stop():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        ci.CorrectionImpact(b,v,record["anchors"],stop)


def test_speech_dependency_on_another_range_is_counted_only_once():
    book,rows,plan,locs = sample()
    original = {k:v for k,v in rows[0].items() if k!="id"}
    spans = [[1,0,5]]
    selection = book.evidence(spans)
    uid = selection["id"]
    speaker = dict(original,origin="speech",term=None,speech=None,refs=[uid],roles={"context":[uid,spans]})
    term = dict(original,speech="speech")
    rows = [dict(row,id=ep.digest(row)) for row in (speaker,term)]
    packet = ep.compile_book(book,plan,rows,guard)
    view = pw.PageProjection(packet,rows,book,locs,guard)
    impact = ci.CorrectionImpact(book,view,packet["anchors"],guard)
    by_row = {view.draft(b["id"])["focus"]:b["id"] for b in view.graph.collection(kind="wiki_block")}
    result = impact.inspect(selection)
    assert result["direct"]==[by_row[rows[0]["id"]]]
    assert result["via"]==[by_row[rows[1]["id"]]]
    assert not pw.PageProjection(packet,rows,book,locs,guard,withdrawn=[uid]).graph.nodes
    both = impact.inspect(book.evidence([[1,0,8]]))
    assert both["direct"]==sorted(by_row.values()) and not both["via"]

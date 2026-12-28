"""The automatic metric is position recovery only. No inferred relevance."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals/weknora"))
import matched_shelf as shelf
from catalog.services.retrieval.weknora import Unavailable


def test_stable_target_may_be_covered_by_another_projection():
    target = dict(edition="one", page=4, start=12, end=49)
    loc = dict(edition="one", segments=[dict(page_number=3, start=1, end=19),
                                       dict(page_number=4, start=0, end=49)])
    refs = dict(wrong=dict(loc,edition="two"), cross=loc)
    assert shelf.rank(["wrong","cross"], target, refs) == 2
    assert shelf.rank(["wrong"], target, refs) is None
    assert shelf.rank(["wrong","cross"], {"doc":"unknown"}, refs) is None
    assert shelf.rank(["cross","wrong"], {"doc":"cross"}, refs) == 1


@pytest.mark.parametrize("page,start,end", [(5,0,50), (4,13,60), (4,0,48), (4,0,0)])
def test_partial_phrase_or_adjacent_page_is_not_a_hit(page,start,end):
    loc = dict(edition="one", segments=[dict(page_number=page, start=start, end=end)])
    assert not shelf.covers(loc, dict(edition="one", page=4,start=12,end=49))


def test_shelf_cannot_issue_unscoped_query(monkeypatch, settings):
    settings.STL_WEKNORA_RECALL = None
    monkeypatch.setattr(shelf, "check_scope", lambda *args: None)
    def reject(**kwargs):
        pytest.fail("no engine IO allowed")
    with pytest.raises(Unavailable):
        shelf.compare("问题", None, [], ["public"], reject, lambda: None)
    with pytest.raises(Unavailable):
        shelf.compare("问题", None, [{"edition":"a"}], ["public"], reject,
                      lambda: None, single="b")


def test_scope_mismatch_stops_both_families(monkeypatch, settings):
    settings.STL_WEKNORA_RECALL = None
    monkeypatch.setattr(shelf, "check_scope", lambda *args: None)
    monkeypatch.setattr(shelf.dp, "current_scopes", lambda *args: ["withdrawn"])
    def reject(*args,**kwargs):
        pytest.fail("mismatched scope reached recall")
    monkeypatch.setattr(shelf.dp,"discovery_candidates",reject)
    with pytest.raises(Unavailable):
        shelf.compare("问题", None, [{"edition":"a","scope":"current"}], ["public"],
                      reject, lambda: None, reverse=True)


def test_shelf_unacknowledged_writes_require_exact_reconciliation():
    from shelf_receipts import audit_batches
    ed = "00000000-0000-4000-8000-000000000001"
    item = dict(edition=ed, access="registered", kw=3, vec=3, n=4, work="w")
    row = dict(edition=ed, scope="p", verified=3, added=2, cross=1, cursor=ed)
    def audit(rows, **kw):
        return audit_batches([item], rows, scope="p", points=3, **kw)
    assert audit([row],unacknowledged=1)["recovered"] == 1
    with pytest.raises(ValueError):
        audit([row])
    for changed in (dict(verified=2), dict(scope="old"), dict(added=4), dict(cross=4)):
        with pytest.raises(ValueError):
            audit([dict(row,**changed)],unacknowledged=1)
    with pytest.raises(ValueError):
        audit([row,row],unacknowledged=1)
    with pytest.raises(ValueError):
        audit_batches([dict(item,access="private")], [row], scope="p", points=3, unacknowledged=1)


def test_shelf_browser_history_needs_an_older_revision_and_api():
    from shelf_receipts import audit_browser
    seen = {}
    state = dict(op="state",ok=True,value=dict(login=1,authStatus=200,refresh=0,seen=seen))
    history = dict(op="history",ok=True,value=dict(items=1,selected=1))
    assert not audit_browser([history,state])["revision_drawer"]
    seen["history"] = 1
    report = audit_browser([history,state])
    assert report["revision_drawer"] and not report["older_revision"]
    assert not report["documents"] and not report["queues"]
    history["value"]["items"] = 2
    assert audit_browser([history,state])["older_revision"]
    state["value"]["refresh"] = 1
    with pytest.raises(ValueError):
        audit_browser([history,state])

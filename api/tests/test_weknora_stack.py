"""Component comparison safety, accounting and provenance."""
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import stack_comparison
    import stack_audit
    return stack_comparison, stack_audit


def test_swap_one_family_at_a_time_and_never_stack(bench):
    run, _ = bench
    from catalog.services.retrieval.weknora import Unavailable
    sources = dict.fromkeys("abcde")
    local = dict(sparse=["a"],contextual=["b"],dense=["c"],limit=20,warnings=[])
    wk = dict(patched=["d"],vector=["e"])
    result = {name:run.combine(name,local,wk,sources) for name in ("SS","SW","WS")}
    assert result["SS"] == dict(sparse=["a"],contextual=["b"],dense=["c"])
    assert result["SW"] == dict(sparse=["a"],contextual=["b"],dense=["e"])
    assert result["WS"] == dict(sparse=["d"],contextual=[],dense=["c"])
    assert local["dense"] == ["c"]
    for invalid in (dict(local,limit=100),dict(local,warnings=["dense_unavailable"]),
                    dict(local,dense=["x"]),dict(local,sparse=["a","a"])):
        with pytest.raises(Unavailable):
            run.combine("SS",invalid,wk,sources)


def test_same_denominator_lost_gained_and_overlap(bench):
    _, audit = bench
    gold = {"x":["a","b"], "y":["c"], "z":["d"]}
    a = {"x":["b","a"], "y":[], "z":[]}
    b = {"x":[],"y":["c"],"z":[]}
    result = audit.table(gold,{"one":a,"two":b},[("one","two")])
    assert result["hits"]["one"]["20"] == 1
    assert result["pairs"]["one__to__two"]["3"] == dict(both=0, lost=1, gained=1, neither=1)
    with pytest.raises(ValueError):
        audit.paired(gold,a,{"x":[]},3)
    assert audit.milliseconds([3,2,4,1]) == dict(n=4,p50=2,p95=4)


def test_do_not_count_degraded_or_disjoint_receipts(bench):
    _, audit = bench
    record = dict(status="ok",pre=["a"],ranked=["a"],ids=["a"],calls=1,windows=1,scored=1)
    audit.check_record(record,{"a":{}},{"a"})
    for field,bad in (("ids",["b"]),("calls",2),("warnings",["reranker_unavailable"]),
                      ("pre",["b"]),("status","degraded"),("ranked",[]),("clipped",True)):
        with pytest.raises(ValueError):
            audit.check_record(dict(record,**{field:bad}),{"a":{}},{"a"})


def test_group_physical_checks_without_reusing_speaker_or_scope(bench):
    _, audit = bench
    ref = dict(edition="e",revision="r",anchor="a",segments=[[1,3,6],[2,0,5]],content_hash="h")
    rows = audit.group_for_review([("q1",ref),("q2",ref),("q1",ref)])
    stats = audit.review_stats(rows)
    assert stats["locations"] == stats["cross_page"] == 1
    assert stats["question_location_pairs"] == 2 and stats["minutes_saved"] is None
    decisions = rows[0]["judgments"]
    decisions[0]["speaker"] = "author"
    assert decisions[1]["speaker"] is None and rows[0]["quote_checked"] is None
    for change in (dict(revision="other"), dict(content_hash="stale"), dict(segments=[[1,3,6]])):
        with pytest.raises(ValueError):
            audit.group_for_review([("q1",ref),("q2",dict(ref,**change))])


def test_draft_recheck_and_batching(monkeypatch, bench):
    _, audit = bench
    from catalog.services.retrieval import weknora_study, weknora_wiki
    sources, refs = {}, []
    for i in range(13):
        k = str(i)
        refs.append(("q",dict(anchor=k,content_hash="h",revision="r",edition="e",segments=[[1,3,6]])))
        src = SimpleNamespace(anchor=k,anchor_hash="h",revision="r",edition="e",access="public",
                              segments=[dict(page_number=1,start=3,end=6)])
        sources[k] = (src, "abc")
    bundle = audit.group_for_review(refs)
    def draft(topic, batch, *args):
        assert topic == "experience"
        return dict(status="draft",page_metadata={"anchors":list(batch)})
    monkeypatch.setattr(weknora_study,"wiki_draft",draft)
    monkeypatch.setattr(weknora_wiki,"_current",lambda meta:{k:{"exact":"abc"} for k in meta["anchors"]})
    pages = list(audit.review_drafts(bundle,sources,{},None,lambda:None))
    assert [len(p["page_metadata"]["anchors"]) for _,p in pages] == [12,1]
    monkeypatch.setattr(weknora_wiki,"_current",lambda meta:{})
    with pytest.raises(ValueError):
        list(audit.review_drafts(bundle,sources,{},None,lambda:None))
    sources["0"][0].access = "private"
    with pytest.raises(ValueError):
        list(audit.review_drafts(bundle,sources,{},None,lambda:None))


def test_budget_profile_is_a_ceiling_within_the_scored_pool(bench):
    _, audit = bench
    offers = {"x":list(range(32)), "y":[35]}
    profile = audit.budget_profile({"x":[23], "y":[35]}, offers)
    assert profile["8"] == dict(retained=1,inputs=9)
    assert profile["24"] == dict(retained=2,inputs=25)
    assert profile["32"] == dict(retained=2,inputs=33)

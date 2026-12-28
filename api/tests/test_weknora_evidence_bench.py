"""The fixtures exercise the checker. They are never scholarly relevance labels."""
import json
from pathlib import Path

import pytest


@pytest.fixture
def rubric(monkeypatch):
    path = Path(__file__).resolve().parents[2]/"evals/weknora"
    monkeypatch.syspath_prepend(str(path))
    import evidence_bench as bench
    data = json.loads((path/"social_cases.json").read_text())
    cases = [dict(c,status="fixture",revision=data["revision"]) for c in data["cases"]]
    return bench, cases, set(data["passages"])


def fixture_run(case, mode="source"):
    claims = [{"fact":name,"citations":fact["alternatives"][0],
               **{k:fact[k] for k in ("speaker","stance","scope")}} for name,fact in case["facts"].items()]
    return dict(question=case["question"], revision=case["revision"], mode=mode,
                abstain=case["insufficient"], claims=claims,
                anchors=sorted({k for claim in claims for k in claim["citations"]}))


def test_same_inputs_and_complete_alternative_bundles(rubric):
    bench,cases,live = rubric
    results = bench.paired_modes(cases,[fixture_run(c,m) for c in cases
                                        for m in ("source","wiki","source_wiki")],live)
    for group in results.values():
        assert len(group)==9
        assert sum(r.get("abstention_correct",False) for r in group.values())==2
        assert all(r["grounded"]==r["required"] for r in group.values() if "required" in r)
    c = cases[0]
    r = fixture_run(c)
    r["claims"][0]["citations"] = ["visit-a","visit-b"]
    r["claims"][1]["citations"] = ["visit-a"]
    assert bench.evaluate(c,r,live)["grounded"]==1
    with pytest.raises(ValueError):
        bench.paired_modes(cases,[fixture_run(c)],live)


def test_citation_is_not_attribution_scope_or_truth(rubric):
    bench,cases,live = rubric
    c = cases[2]
    r = fixture_run(c,"wiki")
    r["claims"][0]["speaker"]="作者"
    r["claims"][1]["stance"]="赞同"
    out = bench.evaluate(c,r,live)
    assert out["cited"]==2 and out["grounded"]==0
    r = fixture_run(c)
    r["claims"][1]["scope"]="所有住户"
    assert bench.evaluate(c,r,live)["grounded"]==1
    r["claims"][0]["citations"]=["generated-wiki-page"]
    assert bench.evaluate(c,r,live)["status"]=="blocked"
    assert bench.evaluate(c,r,live-{"quote"})["status"]=="stale"
    assert bench.evaluate(dict(c,status="pending"),r,live)["status"]=="pending"
    r = fixture_run(cases[-1])
    r["abstain"] = False
    assert not bench.evaluate(cases[-1],r,live)["abstention_correct"]


def test_qrels_need_judgments_and_deduplicated_anchors(rubric):
    bench,_,_ = rubric
    grades={"a":3,"b":1,"c":0}
    assert bench.retrieval_metrics(["a"],grades)["status"]=="pending"
    assert bench.retrieval_metrics(["unknown"],grades,complete=True)["status"]=="pending"
    result = bench.retrieval_metrics(["b","c","a"],grades,complete=True)
    assert result["first_direct"]==3 and result["recall20"]==1 and result["precision5"]==.4
    assert 0 < result["ndcg10"] < 1
    with pytest.raises(ValueError):
        bench.retrieval_metrics(["a","a"],grades,complete=True)


def test_recheck_live_acl_and_refuse_unknown_page(rubric, monkeypatch):
    import review_queue
    from django.core.exceptions import PermissionDenied

    bench,cases,_ = rubric
    c = dict(cases[2],status="human_adjudicated",adjudicator="test",review_receipt="fixture")
    r = fixture_run(c,"source_wiki")
    registry = {"quote":{"anchor":"quote"}}
    seen = []
    actor = object()
    monkeypatch.setattr(review_queue,"resolve_for_review", lambda a,ref:seen.append((a,ref)))
    assert bench.evaluate_current(actor,c,r,registry)["grounded"]==2
    assert seen==[(actor,registry["quote"])]
    def withdraw(*args):
        raise PermissionDenied
    monkeypatch.setattr(review_queue,"resolve_for_review",withdraw)
    assert bench.evaluate_current(actor,c,r,registry)["status"]=="blocked"
    assert bench.evaluate_current(actor,c,r,{})["status"]=="blocked"


def test_cascade_distinguishes_swaps_from_no_change(rubric):
    bench,_,_ = rubric
    targets = {"a":["1","1b"],"b":["2"]}
    original = {"a":["1b"],"b":["3"]}
    changed = {"a":[],"b":["2"]}
    result = bench.audit_cascade(targets,[("before",original),("after",changed)])
    assert result["after"]=={"queries":2,"present":1,"lost":1,"gained":1,"kept":0}
    with pytest.raises(ValueError):
        bench.audit_cascade(targets,[("invalid",{"a":[]})])

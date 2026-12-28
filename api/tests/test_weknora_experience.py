"""Synthetic bounded-source checks. No credentials, external services or runtime changes."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from catalog.services.retrieval import deep_pipeline, experience as exp, weknora as wk
from tests.test_weknora_standard import book
from tests.test_weknora_edition import local_edition


def test_public_verified_equivalents_only():
    valid = dict(query="field work",branch_type="verified_translation",effective_trust_level="verified",
                 ambiguous=False,displayable=True)
    bad = [dict(valid,query="other",**{field:value}) for field,value in (
        ("ambiguous",True),("effective_trust_level","generated"),("displayable",False),
        ("branch_type","historical"),("effective_trust_level","legacy"))]
    assert exp.verified_terms([valid,*bad]) == {"field work"}


def test_no_automatic_reinterpretation_of_actors_and_counts(monkeypatch):
    query="一个人走访六次，和六个人各去一次有什么差别？"
    resolve = Mock(return_value=([],{}))
    monkeypatch.setattr(deep_pipeline,"_query_variants",resolve)
    sample = {"a":(SimpleNamespace(source_revision="r1"),"一人走访六次，每次见同一位住户。"),
              "b":(SimpleNamespace(source_revision="r2"),"六个人各去一次。"),
              "c":(SimpleNamespace(source_revision="r3"),"信任积累。")}
    refs=exp.supporting_refs(query,sample,10)
    assert {r["id"] for r in refs} == {"a","b"}
    assert all(r["source_revision"]==sample[r["id"]][0].source_revision for r in refs)
    resolve.assert_called_once_with(query)


def test_eligibility_does_not_replace_literal_or_filtered_queries():
    assert exp.eligible("看过一次，能说清来龙去脉吗？",{})
    for query in ('“真的一样吗？”','有人说“相同”，对吗？','what is this?', '词条','字'*512+'？'):
        assert not exp.eligible(query,{})
    for key in ("_baseline","_keyword_only","search_scope","languages","authors"):
        assert not exp.eligible("有何差别？",{key:True})


def test_support_protects_the_existing_rerank_limit():
    rows=[dict(id=str(i),source_revision="a") for i in range(50)]
    admitted=exp.admit(rows[:40],rows[:8],rows[32:40],rows[40:],32)
    assert admitted[:24]==rows[:24]
    assert len({r["id"] for r in admitted})==len(admitted)
    assert sum(int(r["id"])>=40 for r in admitted[:32])<=8
    assert rows[40] in admitted[:32] and rows[32] in admitted[:32]
    assert exp.admit(rows,[],[],[],32)==rows


def test_scoped_provider_rechecks_support_and_never_double_embeds(local_edition, monkeypatch):
    sample=local_edition
    key=next(iter(sample.manifest["bindings"]))
    other=next(k for k in sample.manifest["bindings"] if k!=key)
    def ref(k):
        return dict(id=k,source_revision=sample.manifest["bindings"][k]["source"]["source_revision"])
    support=Mock(return_value=[ref(other)])
    monkeypatch.setattr(exp,"supporting_refs",support)
    vector=Mock(return_value=[0.0]*384)
    monkeypatch.setattr(wk,"query_vector",vector)
    sample.client.search=Mock(return_value=[ref(key)])
    def run(enabled=True):
        return wk.scoped_candidates(sample.client,sample.manifest,"同一人每天去，换人有何差别？",
            sample.generation,sample.scopes,["public"],{},{},20,experience=enabled)
    assert "contextual" not in run(False)
    support.assert_not_called()
    sample.client.search.reset_mock()
    vector.reset_mock()
    result=run()
    assert [r["id"] for r in result["contextual"]]==[other]
    assert [c.kwargs["mode"] for c in sample.client.search.call_args_list]==["keyword","vector"]
    vector.assert_called_once()
    sample.client.search.reset_mock()
    sample.manifest["bindings"][other]["source"]["anchor_hash"]="0"*64
    with pytest.raises(wk.Unavailable):
        run()
    sample.client.search.assert_not_called()


def test_incomplete_or_wrong_scope_run_never_opens_locations(tmp_path, monkeypatch):
    from pathlib import Path
    import pytest

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import experience_trial as trial

    open_locations = Mock(side_effect=AssertionError("premature scoring"))
    monkeypatch.setattr(trial, "sealed", open_locations)
    monkeypatch.setattr(trial.tr, "questions", lambda *args: ({"1a": "q", "1b": "r"}, "seal"))
    for name, routes in (("online", ("native", "native_mix", "vector", "meili", "pool")),
                         ("replay", ("patched", "patched_mix")), ("arms", trial.ARMS)):
        for key in ("1a", "1b"):
            for route in routes:
                trial.tr.append(tmp_path/(name+".jsonl"), dict(stamp="st", key=key, route=route,
                    ids=["source"], status="ok", pre=["source"], support=[]))
    with pytest.raises(wk.Unavailable):
        trial.score(tmp_path, "st", {"source": 1})
    for key in ("1a", "1b"):
        trial.tr.append(tmp_path/"diagnostic.jsonl", dict(stamp="st", key=key, route=trial.DIAGNOSTIC,
            ids=["source"], status="ok", pre=["other"], support=[]))
    with pytest.raises(wk.Unavailable):
        trial.score(tmp_path, "st", {"source": 1})
    open_locations.assert_not_called()


def test_paired_trial_preserves_zeros_and_overlap(monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import experience_trial as trial

    assert trial.paired([1, 0, 0, 2], [4, 0, 1, 0]) == {"left":1, "right":1, "neither":1, "both":1}
    assert trial.tr.rank(["other","overlap","original"], ["original","overlap"]) == 2
    assert trial.summarize([0, 0, 1, 20])["top20"] == 2
    assert trial.timing([4, 1, 2, 8]) == {"n":4, "p50":2, "p95":8}


def test_paired_trial_requires_same_source_in_both_wordings(monkeypatch, tmp_path):
    from pathlib import Path
    import pytest

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import experience_trial as trial

    payload = {"questions":[{"key":"2b", "group":"retained"}, {"key":"1a", "group":"spoken"},
                            {"key":"1b", "group":"retained"}, {"key":"2a", "group":"spoken"}]}
    key = {"1a":["a"], "1b":["a"], "2a":["b"], "2b":["b"]}
    monkeypatch.setattr(trial, "sealed", lambda _, name: (payload if name == "questions" else key, "seal"))
    rows = {}
    for k in key:
        for route in (*trial.tr.ROUTES, *trial.ARMS, trial.DIAGNOSTIC):
            found = k in ("1a", "2b")
            ids = key[k][:] if found else []
            rows[k,route] = dict(ids=ids, pre=ids, support=[], status="ok", ms=5, warnings=[],
                                 inference={"calls":1, "elapsed_ms":3})
    monkeypatch.setattr(trial, "checked_runs", lambda *args: rows)
    sources = {"a":1,"b":1}
    data = trial.score(tmp_path, "stamp", sources)
    assert data["spoken_vs_retained"]["stl"] == {"left":1, "right":1}
    assert data["groups"]["spoken"]["paths"]["experience"]["first"] == 1
    key["2b"] = ["a"]
    with pytest.raises(wk.Unavailable):
        trial.score(tmp_path, "stamp", sources)


def test_context_is_a_separate_explicit_choice(book, monkeypatch, settings):
    from catalog.services import discovery_context, discovery_projection, discovery_sessions
    from catalog.services.retrieval.search import retrieve_channel

    _, _, docs, generation, _ = book
    refs = [dict(id=str(d.pk), source_revision=d.source_revision) for d in docs]
    recorded = dict(index_uid="weknora:fixture", version=str(generation.pk), sparse=refs[:1],
                    dense=refs[:1], contextual=refs[1:], reranker_artifact="stl308-fixture")
    monkeypatch.setattr(discovery_projection, "discovery_candidates", lambda *a, **kw: recorded)
    settings.MAC_INTELLIGENCE_ENABLED = False
    settings.MAC_KNOWLEDGE_AUXILIARY_ENABLED = False
    captured = []
    context = Mock(return_value=[{"before":"前文", "after":"后文"}] * 2)
    monkeypatch.setattr(discovery_context, "bounded_parent_contexts", context)

    def observe(query, rows, limit, artifact, *, contexts, **kwargs):
        captured.append((contexts, [r["id"] for r in rows[:limit]]))
        return rows, []

    monkeypatch.setattr(discovery_sessions, "_rerank", observe)
    for flag in (None, "true", False, True):
        settings.STL_WEKNORA_RECALL = {"experience":True}
        if flag is not None:
            settings.STL_WEKNORA_RECALL["experience_context"] = flag
        retrieve_channel("同一人来访，和轮换来访一样吗？", "passages", {}, ["public"], limit=20,
                         request_context={"generation":generation})
    assert [v for v, _ in captured] == [None, None, None, context.return_value]
    assert all(ids == [r["id"] for r in refs] for _, ids in captured)
    context.assert_called_once()
    recorded["reranker_artifact"] = "stl-native-fixture"
    recorded["contextual"] = []
    settings.STL_WEKNORA_RECALL = {}
    retrieve_channel("同一人来访，和轮换来访一样吗？", "passages", {}, ["public"], limit=20,
                     request_context={"generation":generation})
    assert context.call_count == 2

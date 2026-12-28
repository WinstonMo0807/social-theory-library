"""Synthetic controls for the optional public-edition condition trial."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from catalog.services import discovery_inference, discovery_projection
from catalog.services.retrieval import condition_recall as cr, weknora as wk
from tests.test_weknora_standard import book
from tests.test_weknora_edition import local_edition


def test_parts_keep_counts_subjects_and_negation():
    q = "一个人走访六次，六个人各去一次，后面的人没见过前人？"
    assert cr.split_conditions(q,{}) == ("一个人走访六次","六个人各去一次","后面的人没见过前人")
    for value in ('“甲乙丙，丁戊己？”', '「同一人，六个人」', "只有一句话？","去，怎么想？",
                  "同一处，同一处？","一二三，四五六，七八九，十百千，甲乙丙？"):
        assert not cr.split_conditions(value,{})
    for k in ("_baseline","_keyword_only","authors","languages","search_scope"):
        assert not cr.split_conditions(q,{k:True})


def test_balance_breaks_single_clause_dominance_and_keeps_tied_order():
    refs = [{"id":k} for k in "abcd"]
    vectors = dict(a=[1,0], b=[0,1], c=[.7,.7], d=[.7,.7])
    result = cr.balanced(refs, vectors, [[1,0],[0,1]])
    assert [r["id"] for r in result] == list("cdab")
    with pytest.raises(wk.Unavailable):
        cr.balanced(refs[:-1], vectors, [[1,0],[0,1]])


def test_single_tail_embedding_batch_and_no_second_search(monkeypatch):
    rows = [{"id":str(i)} for i in range(100)]
    values = {str(i):[1,0] for i in range(20,100)}
    values.update({"58":[.7,.7],"59":[0,1]})
    lookup = Mock(return_value=values)
    embed = Mock(return_value={"vectors":[[1,0],[0,1]]})
    monkeypatch.setattr(cr, "vectors_for_hits", lookup)
    monkeypatch.setattr(discovery_inference, "embed_texts", embed)
    g = SimpleNamespace(config_snapshot={"embedding_artifact":"pinned"},dimensions=2)
    ctx = {}
    parts = ("同一个人","不同的人")
    assert cr.propose("tail",parts,rows,g,{},ctx) == rows[20:28]
    lookup.assert_not_called()
    for _ in range(2):
        result = cr.propose("clauses",parts,rows,g,{},ctx)
        assert len(result) == 8 and result[0]["id"] == "58"
    embed.assert_called_once_with(list(parts),kind="query",expected_artifact="pinned",expected_dimensions=2)
    assert lookup.call_args.args[1] == rows[20:]


def test_provider_request_shape_is_bounded_and_opt_in(local_edition,monkeypatch):
    s = local_edition
    k, entry = next(iter(s.manifest["bindings"].items()))
    ref = dict(id=k,source_revision=entry["source"]["source_revision"])
    client = SimpleNamespace(kb=s.manifest["kb"],search=Mock(return_value=[ref]))
    vector = Mock(return_value=object())
    monkeypatch.setattr(wk, "query_vector",vector)
    for mode, size in ((None,20),(True,20),("tail",100),("clauses",100)):
        client.search.reset_mock()
        vector.reset_mock()
        reply = wk.scoped_candidates(client,s.manifest,"谁来接手，之前的事情能说清吗？",
            s.generation,s.scopes,["public"],{}, {},20,condition_recall=mode)
        assert [(call.kwargs["mode"],call.args[2]) for call in client.search.call_args_list] == [
            ("keyword",20), ("vector",size)]
        assert "contextual" not in reply
        vector.assert_called_once()


def test_public_vector_bridge_rejects_stale_or_external(local_edition, monkeypatch, settings):
    s = local_edition
    k, entry = next(iter(s.manifest["bindings"].items()))
    ref = dict(id=k,source_revision=entry["source"]["source_revision"])
    originals = wk.approved(s.generation,s.scopes,["public"],{})
    probe = Mock()
    monkeypatch.setattr(discovery_projection, "meili",probe)
    settings.DISCOVERY_INFERENCE_URL = "http://127.0.0.1:1"
    settings.MEILISEARCH_URL = "https://example.invalid"
    with pytest.raises(wk.Unavailable):
        cr.vectors_for_hits(s.generation,[ref],originals)
    settings.MEILISEARCH_URL = "http://127.0.0.1:1"
    with pytest.raises(wk.Unavailable):
        cr.vectors_for_hits(s.generation,[dict(ref,source_revision="retired")],originals)
    probe.assert_not_called()


def test_observed_pressure_blocks_a_return_to_warning(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from pressure_guard import TrialGuard

    for failure in (4,0,OSError("unavailable")):
        sample = Mock(side_effect=[2,failure,2])
        gate = TrialGuard(tmp_path,"test",read=sample)
        gate.check()
        with pytest.raises(InterruptedError):
            gate.check()
        with pytest.raises(InterruptedError):
            gate.check()
        assert sample.call_count == 2
    assert len((tmp_path/"gates.tsv").read_text().splitlines())==3


def test_controls_keep_scope_and_seal_before_scoring(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    import hashlib
    import json

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import condition_trial as trial
    import evidence_bench as bench
    base = tmp_path/"trial"
    base.mkdir(mode=0o700)
    questions = [dict(key=f"{i}{suffix}",text=f"query {i} {label}",group=label)
                 for i in range(2) for suffix,label in zip("abc",["spoken","retained","literal"])]
    gold = {q["key"]:[q["key"][0]] for q in questions}
    seal = {}
    for name,payload in [("questions",dict(questions=questions)),("sealed-key",gold)]:
        data = json.dumps(payload).encode()
        (base/(name+".json")).write_bytes(data)
        seal[name] = hashlib.sha256(data).hexdigest()
    (base/"seal.json").write_text(json.dumps(seal))
    sources = {k:(SimpleNamespace(anchor="anchor"+k,edition="e",revision="r",
                segments=[dict(page_number=1,start=1,end=3)]),"body") for k in ("0","1")}
    for name,routes in [("online",["meili","native","native_mix","vector","pool"]),
                        ("reference",["reference"]),("replay",["patched","patched_mix"]),
                        ("arms",trial.ARMS)]:
        for q in questions:
            if name=="arms" and q["group"]=="literal":
                continue
            for r in routes:
                row=dict(key=q["key"],stamp="s",route=r,ids=["0"],status="ok",ms=1,dense_limit=20,
                         support=[],pre=["0"],windows=1,scored=1,contexts=0,inference=dict(calls=1),warnings=[])
                if name=="arms" and r=="reference_stl" and q["key"]=="1b":
                    last=row
                else:
                    trial.tr.append(base/(name+".jsonl"),row)
    with monkeypatch.context() as context:
        opener = Mock(side_effect=AssertionError("early unseal"))
        context.setattr(trial,"sealed",opener)
        with pytest.raises(wk.Unavailable):
            trial.score(base,"s",sources)
        opener.assert_not_called()
    trial.tr.append(base/"arms.jsonl",last)
    result = trial.score(base,"s",sources)
    assert result["groups"]["literal"]["paths"]["native"]["top20"]==1
    assert result["groups"]["spoken"]["paired"]["stl_vs_clauses"]=={"neither":1,"both":1}
    monkeypatch.setattr("library_audit.check_pressure",lambda:None)
    monkeypatch.setattr("review_queue.check_pressure",lambda:None)
    stats = bench.review_pack(base,base/"review",trial.checks(base,"s",sources),sources,SimpleNamespace(pk=1))
    assert stats==dict(questions=4,question_anchor_pairs=8,human_grades=0,first_pass=8)
    first=json.loads((base/"review"/"first-pass.json").read_text())
    assert all(item["question_status"]=="pending" and item["query_id"] not in gold for item in first["items"])
    assert all("route" not in c and "rank" not in c for item in first["items"] for c in item["candidates"])
    (base/"sealed-key.json").write_text("{}")
    with pytest.raises(ValueError):
        trial.score(base,"s",sources)

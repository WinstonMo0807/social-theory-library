"""Synthetic contract regressions; these are never semantic quality gold."""
from copy import deepcopy
from uuid import uuid4
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from rest_framework.exceptions import ValidationError

from tests.test_knowledge_core import source
from catalog.services.knowledge_sources import snapshot_revision
from catalog.services.intelligence_social import CODEBOOK_IDENTITY, add_window_context, validate
from catalog.services.intelligence_changes import validate_machine_proposals
from catalog.services.retrieval.knowledge_graph import _ppr


def test_sampled_admission_cannot_schedule_a_full_index():
    from catalog.services.social_science_index import request_full_corpus_index
    with patch("catalog.services.discovery_indexing.request_rebuild") as rebuild, pytest.raises(ValidationError):
        request_full_corpus_index(limit=1)
    rebuild.assert_not_called()

def social(revision):
    return {"schema_version": "stl.social-semantics.v1", "source_revision_id": str(revision.pk),
        "codebook": CODEBOOK_IDENTITY, "context_evidence": ["e0"], "processing_status": "partial",
        "semantic_status": "insufficient_evidence", "unresolved_reason": "合成夹具不支持真实解释。",
        "attributions": [], "qualifiers": [], "usages": [], "classifications": []}


@pytest.mark.django_db
def test_social_rejects_fabricated_ranges_and_machine_confirmation(source, admin_user):
    snapshot_revision(source)
    evidence = {"e0": {"segments": [{"page_number": 1, "start": 0, "end": 2, "exact": "前言"}]}}
    assert validate(social(source), source, admin_user, evidence)["processing_status"] == "partial"
    wrong = deepcopy(evidence)
    wrong["e0"]["segments"][0]["exact"] = "错引"
    with pytest.raises(ValidationError):
        validate(social(source), source, admin_user, wrong)
    with pytest.raises(ValidationError):
        validate({**social(source), "review_status": "confirmed"}, source, admin_user, evidence)
    with pytest.raises(ValidationError):
        validate({**social(source), "context_evidence": ["another_book"]}, source, admin_user, evidence)


@pytest.mark.django_db
def test_mcp_prepare_rejects_foreign_or_cyclic_local_dependencies(source, admin_user):
    first, second = str(uuid4()), str(uuid4())
    row = {"id": first, "kind": "entity", "payload": {"kind": "concept", "label": "夹具"}, "dependencies": [second]}
    with pytest.raises(ValidationError):
        validate_machine_proposals(source, [row], admin_user)
    other = {"id": second, "kind": "entity", "payload": {"kind": "concept", "label": "另一个夹具"}, "dependencies": [first]}
    with pytest.raises(ValidationError):
        validate_machine_proposals(source, [row, other], admin_user)


def test_nearby_context_keeps_original_codepoint_offsets_and_window_boundary():
    text = "前言😀并非无条件成立。仅在本范围适用。"
    start = text.index("😀")
    payload = {"evidence": [{"stance": "qualifies", "segments": [{"page_number": 4,
        "start": 100+start, "end": 101+start, "exact": "😀"}]}]}
    metadata = add_window_context(payload, [{"page_number": 4, "start": 100, "end": 100+len(text), "text": text}])
    segment = payload["evidence"][1]["segments"][0]
    assert segment == {"page_number": 4, "start": 100, "end": 100+len(text), "exact": text}
    assert metadata["full_chapter_read"] is False
    assert payload["evidence"][1]["stance"] == "context"


def test_ppr_is_deterministic_and_conserves_dangling_mass():
    graph = {"e:1": {"a:1"}, "a:1": {"e:1", "p:1", "p:2"}, "p:1": {"a:1"}, "p:2": set()}
    diagnostics = {}
    values, rounds = _ppr(graph, {"e:1": 1}, diagnostics=diagnostics)
    assert sum(values.values()) == pytest.approx(1, abs=1e-8)
    assert 0 < rounds <= 40
    assert values == _ppr(graph, {"e:1": 1})[0]
    assert diagnostics["mass"] == pytest.approx(1)


def test_final_path_recheck_never_recalls_and_drops_only_invalid_auxiliary_hit():
    from catalog.services.retrieval import knowledge_graph as graph
    assertion_id = str(uuid4())
    row = {"id": "fixture-doc", "source_revision": "v1", "document_revision_id": "fixture-revision",
        "pdf_page": 1, "start_offset": 0, "end_offset": 5}
    path = {"kind": "graph", "anchor_id": "fixture-anchor", "assertion_ids": [assertion_id],
        "assertion_hashes": {assertion_id: "same"},
        "evidence_segments": [{"page": 1, "start": 0, "end": 5, "text_hash": "slice"}]}
    references = {row["id"]: {**row, "paths": [path], "knowledge_assertion_ids": [assertion_id],
        "retrieved_via": [{"kind": "graph", "source_id": "fixture-anchor", "rank": 1}]}}
    document = SimpleNamespace(pk=row["id"], source_revision="v1", document_revision_id="fixture-revision")
    part = SimpleNamespace(pk="part", anchor_id="fixture-anchor", start=0, end=5, content_hash="slice",
        anchor=SimpleNamespace(document_revision_id="fixture-revision"), page=SimpleNamespace(page_number=1))
    docs = MagicMock()
    docs.filter.return_value.only.return_value = [document]
    with patch.object(graph, "_scope_documents", return_value=docs), patch.object(graph.m.Assertion.objects, "filter"), \
            patch.object(graph, "_visible_statements", return_value=[object()]), \
            patch.object(graph, "_statement_parts", return_value=([{"anchor_id": "fixture-anchor"}], [part])), \
            patch("catalog.services.knowledge_workspace.source_hash", return_value="same") as current_hash, \
            patch.object(graph, "recall", side_effect=AssertionError("must not recall")), \
            patch.object(graph, "_ppr", side_effect=AssertionError("must not walk")):
        result = graph.revalidate_paths([deepcopy(row)], references, ["public"], generation=object(), scopes=["fixture"], filters={})
        assert len(result) == 1 and result[0]["paths"] == [path]
        current_hash.return_value = "changed"
        assert graph.revalidate_paths([deepcopy(row)], references, ["public"], generation=object(), scopes=["fixture"], filters={}) == []
        base = {**row, "family_ranks": {"lexical": 1}}
        retained = graph.revalidate_paths([base], references, ["public"], generation=object(), scopes=["fixture"], filters={})
        assert len(retained) == 1 and retained[0]["paths"] == []


def test_source_draft_preserves_secondary_reference_and_scope_without_seed_identity():
    from catalog.services.intelligence_claim_check import _candidate, _citations, _sentences

    line = "Here women led (Ames 1980, Bates 1984, both cited in Chen 2001)."
    row = {"kind": "paragraph", "page_number": 12, "start": 8, "text": line}
    segments = {"s0": _sentences(row)[0]}
    choice = {"text": "当地由女性领导。", "focus": "s0", "cites": ["s0"],
              "frames": [{"parent": 0, "speaker": "AUTHOR", "mode": "paraphrase",
                          "stance": "uncommitted", "cite": "s0"}],
              "qualifiers": [{"kind": "scope", "text": "当地", "cite": "s0"}]}
    payload = _candidate(choice, segments, ["s0"], {}, "fixture")
    reading = payload["social_context"]
    assert _citations(line) == ("Chen 2001", ["Ames 1980", "Bates 1984"])
    assert _citations("Many people observed this (cited in Chen 2001).") is None
    assert [f["parent_id"] for f in reading["attributions"]] == [None, "a1", "a2", "a2"]
    assert reading["qualifiers"][0]["text"] == line
    assert reading["qualifiers"][0]["scope"] == "当地"
    assert "attribution_id" not in payload
    assert payload["evidence"][0]["segments"][0]["end"] == 8 + len(line)


def test_source_draft_rejects_uncited_speakers_years_and_cross_window_references():
    from catalog.services.intelligence_claim_check import _candidate

    segments = {"s0": {"page_number": 1, "start": 0, "end": 9, "exact": "甲认为成本可能上涨。"}}
    root = {"parent": 0, "speaker": "AUTHOR", "mode": "paraphrase", "stance": "uncommitted", "cite": "s0"}
    child = {**root, "parent": 1, "speaker": "P0"}
    choice = {"text": "成本可能上涨。", "focus": "s0", "cites": ["s0"], "frames": [root, child], "qualifiers": []}
    assert _candidate(choice, segments, ["s0"], {"P0": "甲"}, "fixture")["unresolved_names"] == ["甲"]
    for change in [{"text": "1998年成本上涨。"}, {"text": "19世纪成本上涨。"}, {"text": '在#"年代成本上涨。'}, {"focus": "s1"}, {"cites": ["s1"]},
                   {"frames": [root, {**child, "speaker": "乙"}]}, {"frames": [root, {**child, "parent": 2}]}]:
        with pytest.raises(ValidationError):
            _candidate({**choice, **change}, segments, ["s0"], {"P0": "甲"}, "fixture")


def test_focused_source_window_can_recover_an_unseeded_claim_and_keeps_literal_context(monkeypatch):
    from dataclasses import dataclass
    from types import SimpleNamespace
    from catalog.services import intelligence, intelligence_claim_check as check

    @dataclass
    class Budget:
        max_output_tokens: int = 2400

    excerpt = "收入可能变化。"
    artifact = SimpleNamespace(pk="a", output_hash="h", output={"entities": [], "assertions": []},
        input_manifest={"chapter_path": ["chapter"], "ranges": [
            {"kind": "paragraph", "page_number": 1, "start": 0, "end": len(excerpt), "text": excerpt}]})
    pages = SimpleNamespace(filter=lambda **kw: SimpleNamespace(values_list=lambda *a: [(1, excerpt)]))
    run = SimpleNamespace(document_revision=SimpleNamespace(page_snapshots=pages), created_by=None,
                          document_revision_id="r")
    def answer(run, stage, unit, data, prompt, schema, config, lease):
        assert data["sources"] == {"s0": excerpt} and data["focus"] == ["s0"]
        assert "seed" not in data
        return SimpleNamespace(pk="receipt", output={"unresolved": [], "claims": [
            {"text": "收入可能变化。", "focus": "s0", "cites": ["s0"], "frames": [
                {"speaker": "AUTHOR", "parent": 0, "mode": "author_analysis", "stance": "supports", "cite": "s0"}],
             "qualifiers": [{"kind": "modality", "text": "可能", "cite": "s0"}]}]})
    monkeypatch.setattr(check, "fits_input", lambda *args: True)
    monkeypatch.setattr(intelligence, "_model_artifact", answer)
    monkeypatch.setattr(check, "validate", lambda reading, *args: reading)
    drafts, held = check.compile_windows(run, [artifact], Budget(), None)
    assert not held and len(drafts) == 1
    source, payload, trace = drafts[0]
    assert source is artifact and trace == {"review_artifact_id": "receipt", "response_index": 0}
    assert payload["evidence"][0]["segments"][0]["exact"] == excerpt
    assert payload["social_context"]["qualifiers"][0]["scope"] == "可能"


def test_attribution_reread_verifies_reported_names_and_keeps_document_narrator():
    from catalog.services.intelligence_claim_voice import _decision, source_names
    from catalog.services.intelligence_claim_check import _candidate

    segments = {"s0": {"exact": "林\n海教授认为，正如赵云所言，政策有时失效。", "page_number": 1, "start": 0, "end": 22}}
    people = source_names(["林海", "他人"], segments)
    assert list(people.values()) == ["林海", "赵云"]
    item = {"text": "政策有时失效。", "focus": "s0", "cites": ["s0"], "voice": "reports",
            "outer": "n0", "inner": "n1", "condition": "有时", "cond_cite": "s0"}
    choice = _decision(item, people, segments)
    payload = _candidate(choice, segments, ["s0"], {}, "fixture")
    assert [f["parent_id"] for f in payload["social_context"]["attributions"]] == [None, "a1", "a2"]
    assert payload["unresolved_names"] == ["林海", "赵云"]
    assert payload["conditions"]["scope"] == "有时"
    for change in [{"outer": "n9"}, {"outer": "AUTHOR"}, {"inner": "n0"}, {"cond_cite": "NONE"}]:
        with pytest.raises(ValidationError):
            _decision({**item, **change}, people, segments)


def test_numeric_claim_cannot_recover_an_unreadable_quantity_from_a_damaged_text_layer():
    from catalog.services.intelligence_claim_check import unsupported_quantity
    payload = {"text": "每笔金额为8元。", "social_context": {"context_evidence": ["e0"]},
               "evidence": [{"segments": [{"exact": '每笔金额为8" 元。'}]}]}
    assert unsupported_quantity(payload) == "8元"
    payload["evidence"][0]["segments"][0]["exact"] = "每笔金额为８ 元。"
    assert unsupported_quantity(payload) == ""

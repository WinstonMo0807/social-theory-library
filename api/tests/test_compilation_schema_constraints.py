"""Provider results must enforce the compilation schema before persistence."""
from copy import deepcopy

import pytest

from catalog.services.intelligence_social import schema as social_schema, CODEBOOK_IDENTITY
from catalog.services import intelligence, intelligence_source_spans, knowledge_compilation_plan
from catalog.services.intelligence_provider import prepare_call
from ingestion.services.ai_client import AIInvalidOutput, _validate_schema
from tests.test_candidate_exact_compilation_budget import config


def test_actual_social_version_and_codebook_constants_are_checked():
    properties = social_schema()["properties"]
    for name in ("schema_version", "codebook"):
        specification = properties[name]
        _validate_schema(deepcopy(specification["const"]), specification)
        bad = "different-version" if name == "schema_version" else {
            **CODEBOOK_IDENTITY, "sha256": "different-codebook"}
        with pytest.raises(AIInvalidOutput, match="固定值"):
            _validate_schema(bad, specification)


def test_required_evidence_and_wiki_decision_cannot_be_empty():
    _, analysis = intelligence_source_spans.prepare({"ranges": [
        {"text": "甲", "page_number": 1, "start": 0, "end": 1}]},
        intelligence.ANALYSIS_SCHEMA, entity_references=True)
    span_schema = analysis["properties"]["assertions"]["items"]["properties"]["evidence"]["items"]["properties"]["span_ids"]
    _, _, wiki, _, initial = prepare_call(config(), 6, "", {"assertions": [{"id": "assertion-one"}]},
        knowledge_compilation_plan.wiki_schema())
    assert initial
    for specification in (span_schema, wiki["properties"]["patches"]):
        with pytest.raises(AIInvalidOutput, match="少于"):
            _validate_schema([], specification)
    _validate_schema(["s1"], span_schema)
    with pytest.raises(AIInvalidOutput, match="超过"):
        _validate_schema(["s1"] * 7, span_schema)

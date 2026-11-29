"""Schema/attribution failure cases; synthetic, not a social-science gold set."""
from copy import deepcopy

import pytest
from rest_framework.exceptions import ValidationError

from catalog.models import Assertion
from catalog.services.knowledge_core import create_assertion
from catalog.services.knowledge_sources import snapshot_revision
from catalog.services.social_semantics import SCHEMA_VERSION, validate_social_candidate
from tests.test_knowledge_core import source


pytestmark = pytest.mark.django_db


def candidate(revision):
    return {"schema_version": SCHEMA_VERSION, "codebook": {"id": "synthetic-only", "version": "1", "sha256": "a" * 64},
        "source_revision_id": str(revision.pk), "context_evidence": ["e0"], "processing_status": "complete",
        "semantic_status": "supported", "attributions": [
            {"id": "speaker", "parent_id": None, "proposition_id": "claim", "speech_mode": "direct_quote",
                "stance": "uncommitted", "evidence": ["e0"], "semantic_status": "supported"},
            {"id": "quoted", "parent_id": "speaker", "proposition_id": "claim", "speech_mode": "paraphrase",
                "stance": "opposes", "evidence": ["e0"], "semantic_status": "supported"}],
        "qualifiers": [{"id": "negation", "target_id": "quoted", "kind": "negation", "text": "synthetic",
            "scope": "claim", "evidence": ["e0"], "semantic_status": "supported"}]}


def evidence(revision):
    page = snapshot_revision(revision)[0]
    return {"e0": {"segments": [{"page_number": page.page_number, "start": 0, "end": 2, "exact": page.text[:2]}]}}


def test_nested_roles_and_negation_remain_machine_candidates(source, admin_user):
    raw = candidate(source)
    material = evidence(source)
    checked = validate_social_candidate(raw, revision=source, actor=admin_user, evidence=material)
    assert checked == raw and checked is not raw
    assert checked["attributions"][0]["stance"] == "uncommitted"
    statement = create_assertion({"text": "Synthetic interpretation", "evidence": [{**material["e0"], "stance": "context"}],
        "social_context": checked}, source, admin_user)
    assert statement.origin["social_context"]["qualifiers"][0]["target_id"] == "quoted"
    assert statement.origin["social_review_status"] == "pending"
    assert statement.origin["social_visible_fields"] == []
    assert statement.status == "draft"


@pytest.mark.parametrize("failure", ["cycle", "unknown_parent", "free_source", "confirmed", "free_entity", "missing_scope", "wrong_version", "time_role"])
def test_invalid_interpretation_cannot_be_persisted(source, admin_user, failure):
    raw = candidate(source)
    material = evidence(source)
    if failure == "cycle": raw["attributions"][0]["parent_id"] = "quoted"
    elif failure == "unknown_parent": raw["attributions"][0]["parent_id"] = "missing"
    elif failure == "free_source": raw["qualifiers"][0]["evidence"] = ["another-book"]
    elif failure == "confirmed": raw["confirmed"] = True
    elif failure == "free_entity": raw["attributions"][0]["speaker_id"] = "00000000-0000-0000-0000-000000000001"
    elif failure == "missing_scope": raw["qualifiers"][0]["scope"] = ""
    elif failure == "wrong_version": raw["schema_version"] = "unrecognized"
    else: raw["qualifiers"][0]["time_role"] = "publication"
    with pytest.raises(ValidationError):
        create_assertion({"text": "Synthetic interpretation", "evidence": [{**material["e0"], "stance": "context"}],
            "social_context": raw}, source, admin_user)
    assert not Assertion.objects.exists()


def test_raw_offsets_and_current_access_are_required(source, admin_user, reader_user):
    raw = candidate(source)
    material = evidence(source)
    altered = deepcopy(material)
    altered["e0"]["segments"][0]["exact"] = "invented"
    with pytest.raises(ValidationError):
        validate_social_candidate(raw, revision=source, actor=admin_user, evidence=altered)
    from django.http import Http404
    with pytest.raises(Http404):
        validate_social_candidate(raw, revision=source, actor=reader_user, evidence=material)

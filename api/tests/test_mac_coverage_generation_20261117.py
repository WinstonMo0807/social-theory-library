"""Coverage must describe the queried SQL generation, without index activation."""
from uuid import uuid4

import pytest
from django.utils import timezone

from catalog.discovery_index_models import DiscoverySourceState
from catalog.models import SemanticIndexVersion
from catalog.services import discovery_projection as projection
from catalog.services import discovery_sessions as sessions
from catalog.services.retrieval import coverage
from catalog.services.retrieval.budget import RequestBudget
from catalog.services.retrieval.search import retrieve_channel
from tests.test_discovery_sessions_v308 import fixture_source, make_session

pytestmark = pytest.mark.django_db


def generations():
    edition, asset, _, docs = fixture_source(1)
    active = docs[0].generation
    revision = edition.active_catalog_revision
    DiscoverySourceState.objects.create(generation=active, source_type="edition", source_id=edition.pk,
        source_revision=docs[0].source_revision, expected_count=1, completed_count=1, indexed_at=timezone.now(),
        catalog_revision=revision, document_revision=revision.document_revision,
        indexed_text_checksum=revision.document_revision.text_checksum, indexed_access_status=asset.access_status,
        keyword_count=1, vector_count=1, coverage_verified_at=timezone.now())
    building = SemanticIndexVersion.discovery_objects.create(index_family="discovery", status="building",
        uid=f"candidate-{uuid4().hex}", provider="userProvided", config_snapshot={})
    DiscoverySourceState.objects.create(generation=building, source_type="edition", source_id=edition.pk,
        source_revision=docs[0].source_revision, expected_count=1, completed_count=0)
    return active, building, asset


@pytest.mark.parametrize("large_scope", [False, True])
def test_coverage_counts_use_explicit_generation_and_keep_active_default(monkeypatch, large_scope):
    active, building, _ = generations()
    if large_scope:
        monkeypatch.setattr(coverage, "SCOPE_PREFILTER_LIMIT", 0)
    default = projection.discovery_coverage(["public"])
    candidate = projection.discovery_coverage(["public"], generation=building)
    missing = projection.discovery_coverage(["public"], generation=None)
    assert default["generation"] == str(active.pk) and default["indexed_editions"] == default["passage_count"] == 1
    assert candidate["generation"] == str(building.pk) and candidate["indexed_editions"] == candidate["passage_count"] == 0
    assert candidate["eligible_editions"] == candidate["index_pending_editions"] == 1
    assert missing["generation"] is None and missing["indexed_editions"] == 0
    assert projection.active_generation().pk == active.pk


@pytest.mark.parametrize("pin", ["object", "budget", "missing"])
def test_retrieval_coverage_and_index_share_request_generation(monkeypatch, pin):
    active, building, _ = generations()
    context = {"generation": building} if pin == "object" else {}
    if pin != "object":
        RequestBudget(context).state["generation_id"] = str(building.pk) if pin == "budget" else str(uuid4())
    searches = []
    def search(uid, *args, **kwargs):
        searches.append(uid)
        return {"hits": []}
    monkeypatch.setattr(projection, "candidate_search", search)
    monkeypatch.setattr(projection, "embed_texts", lambda *a, **kw: pytest.fail("unexpected model call"))
    monkeypatch.setattr(projection, "normalize_texts", lambda *a, **kw: pytest.fail("unexpected model call"))
    result = retrieve_channel("synthetic", "passages", {"_keyword_only": True}, ["public"], request_context=context)
    expected = str(building.pk) if pin != "missing" else None
    assert result["coverage"]["generation"] == expected
    assert result["version"] == (expected or "")
    assert result["coverage"]["indexed_editions"] == 0
    assert searches == ([building.uid] if pin != "missing" else [])
    assert projection.active_generation().pk == active.pk


@pytest.mark.parametrize("pin", ["identity", "budget", "missing", "legacy"])
def test_session_coverage_keeps_saved_generation_and_fresh_permissions(pin):
    active, building, asset = generations()
    session = make_session()
    if pin in {"identity", "missing"}:
        session.versions = {"_identity": {"index_generation": str(building.pk) if pin == "identity" else str(uuid4())}}
    elif pin == "budget":
        session.results = {"_request_budget": {"generation_id": str(building.pk)}}
    result = sessions.serialize_session(session, ["public"])["coverage_summary"]
    expected = str(active.pk) if pin == "legacy" else None if pin == "missing" else str(building.pk)
    assert result["generation"] == expected
    assert result["indexed_editions"] == (1 if pin == "legacy" else 0)
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    revoked = sessions.serialize_session(session, ["public"])["coverage_summary"]
    assert revoked["eligible_editions"] == revoked["indexed_editions"] == 0
    assert projection.active_generation().pk == active.pk

"""Characterize remaining legacy clients with a disconnected, in-process HTTP transport."""
import httpx
import pytest

from catalog.services import discovery_indexing, discovery_projection as projection
from catalog.services import search_backend, semantic_search
from catalog.services.claims import indexing as claims
from catalog.services.retrieval import condition_recall, deep_index, weknora
from distribution import index_backup
from ingestion.services import indexing
from tests.test_weknora_standard import book


@pytest.fixture
def unavailable(settings, monkeypatch):
    requests = []

    def disconnected(self, request):
        assert request.url.host == "127.0.0.1" and request.url.port == 9
        requests.append((request.method, request.url.path))
        raise httpx.ConnectError("disconnected fixture", request=request)

    # Isolate from the host's proxy syntax. No HTTP connection is permitted.
    monkeypatch.setattr(httpx._client, "get_environment_proxies", lambda: {})
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", disconnected)
    settings.USE_EXTERNAL_SEARCH = True
    settings.MEILISEARCH_URL = "http://127.0.0.1:9"
    settings.MEILISEARCH_MASTER_KEY = ""
    settings.DISCOVERY_INFERENCE_URL = "http://127.0.0.1:9"
    settings.STL_DEEP_RETRIEVAL_ENABLED = False
    return requests


@pytest.mark.parametrize("required", [True, False])
def test_published_passage_disconnection(unavailable, settings, book, required):
    settings.REQUIRE_EXTERNAL_SEARCH = required
    if required:
        with pytest.raises(httpx.ConnectError):
            search_backend.external_passage_ids("理论", asset_id=str(book[1].pk))
    else:
        assert search_backend.external_passage_ids("理论", asset_id=str(book[1].pk)) is None
    assert unavailable == [("POST", "/indexes/passages/search")]


def test_claim_fallback_identifies_backend_and_error(db, unavailable):
    result = claims.search_claim_index("理论")
    assert (result["backend"], result["error_code"], result["hits"]) == ("database-fallback", "ConnectError", [])
    assert unavailable == [("POST", f"/indexes/{claims.claim_index_uid()}/search")]


def test_no_semantic_filter_relaxation_on_disconnect(unavailable):
    with pytest.raises(httpx.ConnectError):
        semantic_search._post_semantic_search({"q":"理论"}, index_uid="semantic", filters={})
    assert unavailable == [("POST", "/indexes/semantic/search")]


@pytest.mark.parametrize("deferred", [False, True])
def test_generation_unreachable_is_not_empty(unavailable, deferred):
    with pytest.raises(projection.DiscoveryIndexError) as err:
        projection.candidate_search("fixture", {"limit": 5}, "passages", ["public"], {},
                                    deferred=deferred, warnings=[])
    assert err.value.code == "index_unavailable" and "127.0.0.1" not in str(err.value)
    assert unavailable == [("POST", "/indexes/fixture/search")]


def test_conditions_still_require_generation_verification(unavailable, book):
    _, _, docs, generation, scopes = book
    originals = weknora.approved(generation, scopes, ["public"], {})
    refs = [dict(id=str(d.pk), source_revision=d.source_revision) for d in docs]
    with pytest.raises(projection.DiscoveryIndexError) as err:
        condition_recall.vectors_for_hits(generation, refs, originals)
    assert err.value.code == "index_unavailable"
    assert unavailable == [("GET", f"/indexes/{generation.uid}")]


def test_no_local_retirement_on_failed_enumeration(unavailable, book):
    edition, _, docs, generation, _ = book
    with pytest.raises(projection.DiscoveryIndexError) as err:
        discovery_indexing.remove_source(generation, "edition", edition.pk)
    assert err.value.code == "index_unavailable"
    assert unavailable == [("POST", f"/indexes/{generation.uid}/search")]
    for doc in docs:
        doc.refresh_from_db()


def test_deep_retirement_distinguishes_missing_from_unavailable(unavailable, settings, book):
    generation = book[3].pk
    suffix = "a"*64
    settings.STL_DEEP_RETRIEVAL_GENERATION = str(generation)
    settings.STL_DEEP_RETRIEVAL_EMBEDDING_ARTIFACT = "stl4-deep-" + suffix
    settings.STL_DEEP_RETRIEVAL_INDEX_UID = uid = "stl4_deep_" + generation.hex + "_" + suffix
    settings.STL_DEEP_RETRIEVAL_EMBEDDING_DIMENSIONS = 768
    with pytest.raises(projection.DiscoveryIndexError) as err:
        deep_index.remove_source(["source_type = edition"])
    assert err.value.code == "index_unavailable"
    assert unavailable == [("GET", f"/indexes/{uid}")]


@pytest.mark.parametrize("required", [True, False])
def test_passage_retirement_requires_mandatory_backend_for_confirmation(unavailable, settings, book, required):
    settings.REQUIRE_EXTERNAL_SEARCH = required
    if required:
        with pytest.raises(httpx.ConnectError):
            indexing.remove_asset_from_index(book[1])
    else:
        # This legacy API deliberately returns no receipt on optional-backend failure.
        assert indexing.remove_asset_from_index(book[1]) is None
    assert unavailable == [("POST", "/indexes/passages/documents/delete")]


def test_export_precheck_cannot_claim_a_backup(unavailable):
    with pytest.raises(index_backup.BackupIntegrityError) as err:
        index_backup._request("GET", "/version")
    assert isinstance(err.value.__cause__, projection.DiscoveryIndexError)
    assert unavailable == [("GET", "/version")]

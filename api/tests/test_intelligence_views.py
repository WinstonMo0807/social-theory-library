"""Protected interactive-agent API contracts over persisted compilation state."""
from uuid import uuid4

import pytest

from catalog import models as catalog_models
from catalog.services import discovery_projection, discovery_indexing
from catalog.services.retrieval import source_schedule
from catalog.services.knowledge_compilation_plan import wiki_schema
from catalog.services.knowledge_sources import build_structure
from tests.test_knowledge_core import source


pytestmark = pytest.mark.django_db


def _agent_state(source, admin_user):
    structure = build_structure(source)
    run = catalog_models.CurationRun.objects.create(
        work=source.asset.edition.work,
        edition=source.asset.edition,
        document_revision=source,
        structure=structure,
        scope={"mode": "whole"},
        status="waiting",
        stage=6,
        execution_mode="agent",
        plan_version=2,
        input_hash="a" * 64,
        request_id=uuid4(),
        created_by=admin_user,
    )
    subscription = catalog_models.KnowledgeCompilation.objects.create(
        edition=source.asset.edition,
        enabled=True,
        execution_mode="agent",
        latest_run=run,
        updated_by=admin_user,
    )
    artifact = catalog_models.CurationArtifact.objects.create(
        run=run,
        stage=6,
        unit="page:work:0",
        cache_key="b" * 64,
        schema_version="stl4-wiki-v2",
        status="waiting_agent",
        input_manifest={
            "plan": "page-batches-v2",
            "assertions": [],
            "existing_blocks": [],
            "omitted_context_blocks": [],
        },
        execution_request={
            "prompt": "仅依据已保存窗口返回待审知识页草稿。",
            "schema": {**wiki_schema(), "required": ["patches", "covered_assertion_ids"]},
            "run_version": run.version,
        },
    )
    run.status = "waiting_agent"
    run.save(update_fields=["status", "updated_at"])
    return subscription, run, artifact


def test_interactive_compilation_packet_and_result_follow_the_saved_contract(
    api_client, admin_user, source, monkeypatch,
):
    subscription, run, artifact = _agent_state(source, admin_user)
    api_client.force_authenticate(admin_user)

    detail = api_client.get(
        f"/api/catalog/admin/knowledge-compilations/{subscription.pk}/"
    )
    assert detail.status_code == 200
    assert detail.data["waiting_artifact_id"] == str(artifact.pk)
    assert detail.data["waiting_packet"]["input_hash"] == artifact.cache_key

    packet = api_client.get(
        f"/api/catalog/admin/intelligence/artifacts/{artifact.pk}/packet/"
    )
    assert packet.status_code == 200
    assert packet.data["run_version"] == run.version
    assert packet.data["schema"]["required"] == ["patches", "covered_assertion_ids"]

    monkeypatch.setattr("catalog.services.intelligence.schedule", lambda _run: None)
    result = api_client.post(
        f"/api/catalog/admin/intelligence/artifacts/{artifact.pk}/result/",
        {
            "input_hash": artifact.cache_key,
            "run_version": run.version,
            "output": {"patches": [], "covered_assertion_ids": []},
            "executor_label": "hermes-local-agent",
        },
        format="json",
        HTTP_X_EDITOR_OWNER=str(admin_user.pk),
    )
    assert result.status_code == 200
    assert result.data["artifact_id"] == str(artifact.pk)
    artifact.refresh_from_db()
    run.refresh_from_db()
    assert artifact.status == "succeeded"
    assert artifact.executor_id == "hermes-local-agent"
    assert run.status == "waiting"


def test_compilation_command_rejects_unknown_action_without_mutating_state(
    api_client, admin_user, source,
):
    subscription = catalog_models.KnowledgeCompilation.objects.create(
        edition=source.asset.edition,
        enabled=False,
        execution_mode="agent",
        updated_by=admin_user,
    )
    api_client.force_authenticate(admin_user)
    response = api_client.post(
        f"/api/catalog/admin/knowledge-compilations/{subscription.pk}/commands/",
        {"action": "stop"},
        format="json",
        HTTP_X_EDITOR_OWNER=str(admin_user.pk),
    )
    assert response.status_code == 400
    subscription.refresh_from_db()
    assert subscription.enabled is False and subscription.latest_run_id is None


def test_interactive_writes_require_current_editor_owner_header(api_client, admin_user, source):
    subscription = catalog_models.KnowledgeCompilation.objects.create(
        edition=source.asset.edition,
        enabled=False,
        execution_mode="agent",
        updated_by=admin_user,
    )
    api_client.force_authenticate(admin_user)
    url = f"/api/catalog/admin/knowledge-compilations/{subscription.pk}/commands/"
    for headers in ({}, {"HTTP_X_EDITOR_OWNER": "00000000-0000-0000-0000-000000000000"}):
        response = api_client.post(url, {"action": "stop"}, format="json", **headers)
        assert response.status_code == 403
    subscription.refresh_from_db()
    assert subscription.enabled is False and subscription.latest_run_id is None


def test_agent_result_requires_current_editor_owner_header(api_client, admin_user, source):
    _subscription, run, artifact = _agent_state(source, admin_user)
    api_client.force_authenticate(admin_user)
    payload = {
        "input_hash": artifact.cache_key,
        "run_version": run.version,
        "output": {"patches": [], "covered_assertion_ids": []},
        "executor_label": "hermes-local-agent",
    }
    url = f"/api/catalog/admin/intelligence/artifacts/{artifact.pk}/result/"
    missing = api_client.post(url, payload, format="json")
    mismatched = api_client.post(
        url,
        payload,
        format="json",
        HTTP_X_EDITOR_OWNER="00000000-0000-0000-0000-000000000000",
    )
    assert missing.status_code == mismatched.status_code == 403
    artifact.refresh_from_db()
    assert artifact.status == "waiting_agent"


def test_completed_agent_artifact_has_no_readable_or_writable_packet(
    api_client, admin_user, source,
):
    subscription, run, artifact = _agent_state(source, admin_user)
    artifact.status = "succeeded"
    artifact.output = {"patches": [], "covered_assertion_ids": []}
    artifact.output_hash = "c" * 64
    artifact.save(update_fields=["status", "output", "output_hash", "updated_at"])
    api_client.force_authenticate(admin_user)

    packet = api_client.get(
        f"/api/catalog/admin/intelligence/artifacts/{artifact.pk}/packet/"
    )
    assert packet.status_code == 400

    result = api_client.post(
        f"/api/catalog/admin/intelligence/artifacts/{artifact.pk}/result/",
        {
            "input_hash": artifact.cache_key,
            "run_version": run.version,
            "output": {"patches": [], "covered_assertion_ids": []},
            "executor_label": "hermes-local-agent",
        },
        format="json",
        HTTP_X_EDITOR_OWNER=str(admin_user.pk),
    )
    assert result.status_code == 400
    artifact.refresh_from_db()
    assert artifact.status == "succeeded"


def test_withdrawn_publication_requests_bounded_index_cleanup(
    source, monkeypatch, django_capture_on_commit_callbacks,
):
    edition = source.asset.edition
    edition.state = "withdrawn"
    edition.save(update_fields=["state", "updated_at"])
    generation = catalog_models.SemanticIndexVersion.objects.create(
        index_family="discovery", uid="withdrawal-cleanup", provider="local", status="active",
    )
    calls = []
    monkeypatch.setattr(discovery_indexing, "enabled", lambda: True)
    monkeypatch.setattr(discovery_projection, "active_generation", lambda: generation)
    monkeypatch.setattr(
        discovery_indexing,
        "schedule_sources",
        lambda *args, **kwargs: calls.append(kwargs),
    )

    with django_capture_on_commit_callbacks(execute=True):
        source_schedule.publication_changed(edition.pk)

    assert calls == [{"source_keys": {"edition": [edition.pk]}, "cleanup": True}]


def test_external_index_identity_requires_uid(db, monkeypatch):
    generation = catalog_models.SemanticIndexVersion.objects.create(
        index_family="discovery", uid="identity-check", provider="local", status="active",
    )
    monkeypatch.setattr(discovery_projection, "meili", lambda *args, **kwargs: {})
    with pytest.raises(discovery_projection.DiscoveryIndexError) as raised:
        discovery_projection.verify_generation_index(generation)
    assert raised.value.code == "index_identity_drift"

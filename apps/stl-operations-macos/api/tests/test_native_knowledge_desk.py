"""Desktop-specific safeguards: no cross-session disclosure, duplicate work or stale mutations."""

from uuid import uuid4

import pytest
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog import models as m
from catalog.services import operations_desk as desk
from catalog.services.editorial_issues import EditConflict
from ingestion.models import AuditEvent
from tests.test_knowledge_core import source
from tests.test_intelligence_views import _agent_state


def call(name, key, version, **kw):
    return dict(name=name, key=str(key), version=str(version), request=str(uuid4()), **kw)


def test_only_aggregate_is_available_without_a_staff_session(db, reader_user):
    summary = desk.display({"route": "home"}, None, None, {})
    assert summary["metrics"][0]["value"] == "0"
    for user in [None, reader_user]:
        with pytest.raises(PermissionDenied):
            desk.display({"route": "artifacts"}, user, None, {})
    with pytest.raises(PermissionDenied):
        desk.command(call("cancelRun", uuid4(), 1), reader_user)


def test_native_stage_is_scoped_versioned_and_idempotent(source, admin_user, monkeypatch):
    _, run, artifact = _agent_state(source, admin_user)
    monkeypatch.setattr("catalog.services.intelligence.schedule", lambda *args: None)
    opts = {
        "executor": "fixture",
        "output": {"patches": [], "covered_assertion_ids": []},
    }
    packet = desk.display({"route": "agentPacket", "key": str(artifact.pk)}, admin_user, None, {})
    assert packet["groups"][0]["rows"]
    payload = call("stageResult", artifact.pk, f"{run.version}/{artifact.cache_key}", options=opts)
    result = desk.command(payload, admin_user)
    assert desk.command(payload, admin_user) == result
    with pytest.raises(EditConflict):
        desk.command({**payload, "options": {**opts, "executor": "other"}}, admin_user)
    with pytest.raises(ValidationError):
        desk.display({"route": "agentPacket", "key": str(artifact.pk)}, admin_user, None, {})
    assert AuditEvent.objects.filter(action="native_knowledge.stageResult").count() == 1


def test_revision_scope_subscription_and_commands(source, admin_user, monkeypatch):
    ed = source.asset.edition
    pub = m.CatalogPublicationRevision.objects.create(
        edition=ed,
        revision=1,
        status="active",
        reader_asset=source.asset,
        document_revision=source,
        fulltext_ready=True,
    )
    ed.active_catalog_revision = pub
    ed.save(update_fields=["active_catalog_revision"])
    monkeypatch.setattr("catalog.services.intelligence.schedule", lambda *args: None)
    monkeypatch.setattr("catalog.services.knowledge_compilation.reconcile", lambda *args, **kwargs: None)
    version = f"{source.pk}/-"
    with pytest.raises(ValidationError):
        desk.command(
            call(
                "oneRun",
                ed.pk,
                version,
                options={"scope": {"mode": "pages", "start": 1, "end": 1000}},
            ),
            admin_user,
        )
    req = call(
        "oneRun",
        ed.pk,
        version,
        options={"scope": {"mode": "pages", "start": 1, "end": 1}},
    )
    ret = desk.command(req, admin_user)
    assert ret == desk.command(req, admin_user)
    run = m.CurationRun.objects.get(pk=ret["link"]["key"])
    assert run.scope["end"] == 1 and run.execution_mode == "agent"
    cancel = call("cancelRun", run.pk, run.version)
    desk.command(cancel, admin_user)
    assert desk.command(cancel, admin_user)["link"]["key"] == str(run.pk)
    with pytest.raises(EditConflict):
        desk.command(call("resumeRun", run.pk, run.version), admin_user)
    run.refresh_from_db()
    desk.command(call("resumeRun", run.pk, run.version), admin_user)
    desk.command(call("enable", ed.pk, version), admin_user)
    sub = m.KnowledgeCompilation.objects.get(edition=ed)
    assert sub.enabled and sub.execution_mode == "agent"
    with pytest.raises(EditConflict):
        desk.command(call("disable", ed.pk, version), admin_user)
    desk.command(call("disable", ed.pk, f"{source.pk}/{sub.updated_at.isoformat()}"), admin_user)
    sub.refresh_from_db()
    assert not sub.enabled


def test_native_review_records_a_draft_decision_and_rejects_a_stale_version(source, admin_user):
    s = m.ChangeSet.objects.create(
        document_revision=source,
        created_by=admin_user,
        request_id=uuid4(),
        input_hash="f" * 64,
    )
    item = m.ChangeItem.objects.create(
        changeset=s,
        kind="entity",
        fingerprint="e" * 64,
        payload={"label": "测试实体", "kind": "concept"},
    )
    d = desk.display({"route": "suggestion", "key": str(item.pk)}, admin_user, None, {})
    assert "deferred" in [a["name"] for a in d["actions"]]
    req = call("deferred", item.pk, s.version, options={"note": "需要核对出处。"})
    assert desk.command(req, admin_user) == desk.command(req, admin_user)
    item.refresh_from_db()
    assert (item.decision, item.decision_note) == ("deferred", "需要核对出处。")
    with pytest.raises(ValidationError):
        desk.command(call("accepted", item.pk, s.version), admin_user)
    assert not item.application


def test_report_paths_are_allowlisted(admin_user, tmp_path):
    from django.http import Http404

    with pytest.raises(Http404):
        desk.display(
            {"route": "report", "key": "../secrets"},
            admin_user,
            None,
            {"audit": str(tmp_path)},
        )
    missing = desk.display({"route": "report", "key": "wiki"}, admin_user, None, {"audit": str(tmp_path)})
    assert "无法读取" in missing["note"]


def test_native_corpus_check_resumes_at_the_saved_offset(admin_user, tmp_path, monkeypatch):
    from catalog.services import operations_sampling as sampling

    tested = []
    monkeypatch.setattr(sampling, "current_plan", lambda: ("g", [{"id": "1"}, {"id": "2"}]))

    def sample(manifest, generation, user):
        tested.append(manifest["id"])
        return {
            "edition": manifest["id"],
            "title": "测试样书",
            "state": "miss",
            "note": "未进入前十。",
        }

    monkeypatch.setattr(sampling, "check_one", sample)
    original = call("start", uuid4(), 1)
    start = {"mode": "start", "request": original["request"]}
    first = sampling.sample_op(start, admin_user, tmp_path)["sample"]
    assert sampling.sample_op(start, admin_user, tmp_path)["sample"] == first
    step = {"run": first["run"], "mode": "next", "offset": 0}
    assert sampling.sample_op(step, admin_user, tmp_path)["sample"]["checked"] == 1
    assert sampling.sample_op(step, admin_user, tmp_path)["sample"]["checked"] == 1
    assert sampling.sample_op({"mode": "read"}, admin_user, tmp_path)["sample"]["checked"] == 1
    with pytest.raises(EditConflict):
        sampling.sample_op(
            {"mode": "start", "request": str(uuid4()), "run": first["run"]},
            admin_user,
            tmp_path,
        )
    result = sampling.sample_op({**step, "offset": 1}, admin_user, tmp_path)
    assert result["sample"]["checked"] == 2 and tested == ["1", "2"]
    assert result["metrics"][-1]["value"] == "2"


def test_failure_desk_reports_scope_and_forwards_checked_ocr_commands(source, admin_user):
    from ingestion.models import ProcessingJob
    from catalog.services.operations_recovery import page_ranges

    j = ProcessingJob.objects.create(
        asset=source.asset,
        edition=source.asset.edition,
        job_type="ocr",
        status="failed",
        stats={
            "requested_mode": "selected_pages",
            "requested_page_indexes": [1, 2],
            "total_pages": 2,
            "active_page_indexes": [1, 2],
            "completed_page_indexes": [1],
        },
    )
    options = desk.display({"route": "processingOptions", "key": str(j.pk)}, admin_user, None, {})
    action = next(a for a in options["actions"] if a["name"] == "retryPages")
    calls = []

    def record(view, method, body):
        calls.append(body)
        return {"job_id": str(j.pk)}

    req = call("retryPages", j.pk, action["version"], options={"pages": [2]})
    assert desk.command(req, admin_user, record) == desk.command(req, admin_user, record)
    assert len(calls) == 1 and calls[0]["page_indexes"] == [2] and calls[0]["action"] == "retry"
    assert page_ranges([1, 2, 3, 6, 8, 9]) == "1–3、6、8–9"
    assert desk.display({"route": "failures"}, admin_user, None, {})["groups"]
    assert desk.display({"route": "ocrConfig"}, admin_user, None, {})["groups"]


def test_retry_compilation_preserves_original_revision_and_failed_artifacts(
    source, admin_user, monkeypatch
):
    _, r, a = _agent_state(source, admin_user)
    r.status = "failed"
    r.execution_mode = "provider"
    r.save()
    monkeypatch.setattr("catalog.services.intelligence.schedule", lambda *args: None)
    req = call(
        "retryAsAgent",
        r.pk,
        r.version,
        options={"scope": {"mode": "pages", "start": 2, "end": 2}},
    )
    result = desk.command(req, admin_user)
    assert result == desk.command(req, admin_user)
    new = m.CurationRun.objects.get(pk=result["link"]["key"])
    r.refresh_from_db()
    assert r.status == "failed" and r.artifacts.filter(pk=a.pk).exists()
    assert (
        new.execution_mode == "agent"
        and new.document_revision_id == r.document_revision_id
        and new.scope["end"] == 2
    )


def test_generation_switch_requires_owner_and_current_version(admin_user, superadmin_user):
    from catalog.services.operations_recovery import INDEX_ID

    with pytest.raises(PermissionDenied):
        desk.command(call("buildIndex", INDEX_ID, "-"), admin_user)
    with pytest.raises(EditConflict):
        desk.command(call("buildIndex", INDEX_ID, "old"), superadmin_user)


def test_native_probe_keeps_receipt_and_reads_service_history(admin_user):
    from catalog.services.operations_execution import ident

    check = desk.display({"route": "serviceTest", "key": "database"}, admin_user, None, {})
    action = check["actions"][0]
    assert action["name"] == "runProbe" and action["key"] == str(ident("database"))
    calls = []

    def invoke(view, method, body):
        calls.append(body)
        return {"status": m.HealthCheckRun.Status.values[0]}

    command = call(action["name"], action["key"], action["version"])
    receipt = desk.command(command, admin_user, invoke)
    assert desk.command(command, admin_user, invoke) == receipt
    assert calls == [{"action": "run_probe", "probe_key": "database"}]
    assert desk.display({"route": "capacity"}, admin_user, None, {})["title"] == "执行队列"


def test_literal_search_uses_page_order_and_requires_live_matching_engine_documents(db, monkeypatch):
    from catalog.discovery_index_models import DiscoveryDocument
    from catalog.services import operations_checks as checks

    generation = m.SemanticIndexVersion.discovery_objects.create(
        uid="trial-ranking", index_family="discovery"
    )
    ed = m.Edition.objects.create(work=m.Work.objects.create(title="片段顺序"))

    def document(page, scope="edition:v1"):
        return DiscoveryDocument.objects.create(
            generation=generation,
            channel="passages",
            source_type="edition",
            source_id=ed.pk,
            edition=ed,
            source_revision="v1",
            scope_token=scope,
            keyword_ready=True,
            payload={"page_index": page},
            text="© Éditions Nathan",
            normalized_text="éditions nathan",
        )

    later, first, absent, stale, other = (
        document(12),
        document(2),
        document(1),
        document(3),
        document(1, "edition:old"),
    )

    def engine(method, path, body, **kw):
        if path.endswith("/search"):
            assert body["q"] == "ditions Nathan"
            return {"hits": [{"id": str(later.pk), "source_revision": "v1"}]}
        assert set(body["ids"]) == {str(d.pk) for d in [first, later, absent, stale]}
        return {
            "results": [
                {
                    "id": str(d.pk),
                    "scope_token": d.scope_token,
                    "source_revision": d.source_revision,
                    "channel": d.channel,
                    "normalized_text": "incorrect" if d == stale else d.normalized_text,
                }
                for d in [later, first, stale]
            ]
        }

    monkeypatch.setattr(checks, "meili", engine)
    hits = checks.keyword_hits(
        generation, {"scope_token": "edition:v1", "source_revision": "v1"}, "ditions Nathan"
    )
    assert [h["id"] for h in hits] == [str(first.pk), str(later.pk)]


def test_trial_views_keep_evidence_and_commands_in_their_own_database(source, admin_user, reader_user):
    from catalog.services import operations_trial as trial

    _, r, a = _agent_state(source, admin_user)
    r.status = "failed"
    r.save()
    data = dict(route="run", key=str(r.pk), page=1, query="", filter="")
    b = trial.view(data, admin_user, "trial")
    assert "trial.retryAsAgent" in [item["name"] for item in b["actions"]]
    assert all(
        row["link"]["route"].startswith("trial.") for g in b["groups"] for row in g["rows"] if row["link"]
    )
    book = trial.view({**data, "route": "book", "key": str(r.edition_id)}, admin_user, "trial")
    assert book["metrics"][0]["value"] == "1"
    with pytest.raises(PermissionDenied):
        trial.exchange({"route": "candidate"}, reader_user, "/unused")
    with pytest.raises(PermissionDenied):
        trial.exchange({"op": "deskCommand", "name": "article.retryAsAgent"}, admin_user, "/unused")


def test_only_an_old_unclaimed_trial_run_can_be_retried_while_marked_running(
    source, admin_user, monkeypatch
):
    from datetime import timedelta
    from django.utils import timezone
    from catalog.services import operations_trial as trial

    _, run, _ = _agent_state(source, admin_user)
    run.status = "running"
    run.save()
    body = call(
        "retryAsAgent", run.pk, run.version, options={"scope": {"mode": "pages", "start": 2, "end": 2}}
    )
    with pytest.raises(EditConflict):
        desk.command(body, admin_user, trial_retry=True)
    m.CurationRun.objects.filter(pk=run.pk).update(updated_at=timezone.now() - timedelta(days=2))
    run.refresh_from_db()
    assert trial.unattended(run)
    with pytest.raises(EditConflict):
        desk.command(body, admin_user)
    monkeypatch.setattr("catalog.services.intelligence.schedule", lambda r: None)
    result = desk.command(body, admin_user, trial_retry=True)
    assert result == desk.command(body, admin_user, trial_retry=True)
    assert m.CurationRun.objects.get(pk=run.pk).status == "running"


def test_trial_filters_keep_old_running_separate_from_queue(source, admin_user):
    from datetime import timedelta
    from django.utils import timezone
    from catalog.services.operations_trial import books

    _, run, _ = _agent_state(source, admin_user)
    def filtered(key):
        return books({"query": "", "filter": key, "page": 1})["groups"][-1]["rows"]
    m.CurationRun.objects.filter(pk=run.pk).update(status="running", demand=None,
        updated_at=timezone.now()-timedelta(days=2))
    assert len(filtered("unattended")) == 1
    assert not filtered("waiting")
    m.CurationRun.objects.filter(pk=run.pk).update(status="waiting")
    assert not filtered("unattended")
    assert len(filtered("waiting")) == 1

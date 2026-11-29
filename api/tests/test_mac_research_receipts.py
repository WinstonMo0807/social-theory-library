"""Backend request/receipt boundaries; mocked generation is not model quality."""
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from catalog.discovery_models import DiscoverySearchSession
from catalog.models import SemanticIndexVersion
from catalog.services.mac_research import KEY, run
from catalog.services.retrieval.budget import BudgetExhausted

pytestmark = pytest.mark.django_db


@contextmanager
def owner(_):
    connection.ensure_connection()
    yield connection.connection


def fixture(actor, settings):
    settings.MAC_INTELLIGENCE_ENABLED = settings.MAC_BOUNDED_RESEARCH_ENABLED = True
    generation = SemanticIndexVersion.discovery_objects.create(uid="receipt-" + uuid4().hex,
        index_family="discovery", status="active", provider="fixture",
        config_snapshot={"generation_artifact": "synthetic-only"})
    return DiscoverySearchSession.objects.create(owner=actor, query="synthetic scope", status="completed",
        access_statuses=["public", "registered"], expires_at=timezone.now()+timedelta(hours=1),
        versions={"_identity": {"index_generation": str(generation.pk)}})


def test_completed_research_reuses_receipt_without_new_model_calls(admin_user, settings):
    session = fixture(admin_user, settings)

    def answer(question, *, request_context, **kwargs):
        request_context["persist_budget"]({"generation_calls": ["gap_plan"], "rerank_windows": 32})
        request_context["save_stage"]("gap_plan", {"queries": []})
        assert request_context["load_stage"]("gap_plan") == {"queries": []}
        return {"claims": [], "rows": [], "status": "insufficient_evidence",
                "warnings": [{"code": "resource_pressure", "message": "候选资源不足。"}]}

    with patch("catalog.services.mac_research._owner", owner), patch("catalog.services.retrieval.answer.answer", side_effect=answer) as model:
        first = run(session.pk, admin_user)
        repeated = run(session.pk, admin_user)
    assert model.call_count == 1 and first["request_id"] == repeated["request_id"]
    assert first["warnings"] == repeated["warnings"] == [{"code": "resource_pressure", "message": "候选资源不足。"}]
    session.refresh_from_db()
    assert session.results[KEY]["stages"]["gap_plan"] == {"queries": []}
    assert session.status == "completed"


def test_other_owner_cannot_start_research(admin_user, reader_user, settings):
    session = fixture(admin_user, settings)
    with pytest.raises(NotFound):
        run(session.pk, reader_user)


def test_canceled_execution_cannot_save_late_stage(admin_user, settings):
    session = fixture(admin_user, settings)

    def answer(question, *, request_context, **kwargs):
        DiscoverySearchSession.objects.filter(pk=session.pk).update(status="canceled")
        request_context["save_stage"]("answer", {"claims": []})
        raise AssertionError("late result was accepted")

    with patch("catalog.services.mac_research._owner", owner), patch("catalog.services.retrieval.answer.answer", side_effect=answer):
        with pytest.raises(BudgetExhausted):
            run(session.pk, admin_user)
    session.refresh_from_db()
    assert "answer" not in session.results[KEY]["stages"]


def test_explicit_generator_is_pinned_without_changing_index(admin_user, settings):
    session = fixture(admin_user, settings)
    artifact = "stl-native-" + "a" * 64
    seen = []

    def answer(question, *, request_context, **kwargs):
        seen.append(request_context["generation_artifact"])
        assert request_context["generation"].config_snapshot["generation_artifact"] == "synthetic-only"
        return {"claims": [], "rows": [], "status": "insufficient_evidence"}

    with patch("catalog.services.mac_research._owner", owner), patch("catalog.services.retrieval.answer.answer", side_effect=answer):
        first = run(session.pk, admin_user, generation_artifact=artifact)
        replay = run(session.pk, admin_user)
        with pytest.raises(ValidationError, match="不能在同一请求中替换"):
            run(session.pk, admin_user, generation_artifact="stl-native-" + "b" * 64)
    assert seen == [artifact]
    assert first["generation_artifact"] == replay["generation_artifact"] == artifact
    session.refresh_from_db()
    assert session.results[KEY]["generation_artifact"] == artifact
    generation = SemanticIndexVersion.discovery_objects.get(pk=session.results[KEY]["index_generation"])
    assert generation.config_snapshot == {"generation_artifact": "synthetic-only"}


def test_historical_receipt_keeps_original_generator(admin_user, settings):
    session = fixture(admin_user, settings)
    with patch("catalog.services.mac_research._owner", owner), patch("catalog.services.retrieval.answer.answer", return_value={"claims": [], "rows": []}) as model:
        run(session.pk, admin_user)
        session.refresh_from_db()
        del session.results[KEY]["generation_artifact"]
        session.save(update_fields=["results"])
        replay = run(session.pk, admin_user)
        with pytest.raises(ValidationError):
            run(session.pk, admin_user, generation_artifact="stl-native-" + "a" * 64)
    assert model.call_count == 1
    assert replay["generation_artifact"] == "synthetic-only"


@pytest.mark.parametrize("artifact", ["", "stl-native-short", "stl-native-" + "z" * 64, 7])
def test_invalid_explicit_generator_never_starts_model(admin_user, settings, artifact):
    session = fixture(admin_user, settings)
    with patch("catalog.services.mac_research._owner", owner), patch("catalog.services.retrieval.answer.answer") as model:
        with pytest.raises(ValidationError):
            run(session.pk, admin_user, generation_artifact=artifact)
    assert not model.called
    session.refresh_from_db()
    assert KEY not in session.results


@pytest.mark.parametrize("historic", [False, True])
def test_replay_filters_generated_gaps_and_queries_by_original_stage_sources(admin_user, settings, historic):
    from catalog.services.retrieval.budget import evidence_key
    session = fixture(admin_user, settings)
    row = {"id": str(uuid4()), "source_revision": "r1"}
    other = {"id": str(uuid4()), "source_revision": "r2"}
    key, other_key = evidence_key(row), evidence_key(other)
    question = "限读材料中的待查问题"
    gap = "仅第二条材料中的线索"

    def answer(query, *, request_context, **kwargs):
        for name, inputs in (("answer", [key, other_key]), ("gap_plan", [other_key])):
            stage = {"output": {}}
            if not historic:
                stage["input_evidence_ids"] = inputs
            request_context["save_stage"](name, stage)
        request_context["persist_budget"]({"queries": [question], "generation_calls": ["gap_plan", "answer"]})
        return {"claims": [{"text": "第一条的判定", "evidence_ids": [key]}],
                "rows": [row, other], "status": "candidate", "unresolved": [gap]}

    with (patch("catalog.services.mac_research._owner", owner),
          patch("catalog.services.retrieval.answer.answer", side_effect=answer) as model,
          patch("catalog.services.discovery_projection.validate_discovery_results",
                side_effect=[[row, other], [row], []]),
          patch("catalog.services.retrieval.locators.attach_locators", side_effect=lambda rows: rows)):
        first = run(session.pk, admin_user)
        session.refresh_from_db()
        saved = session.results[KEY]
        partial = run(session.pk, admin_user)
        empty = run(session.pk, admin_user)
    assert first["unresolved"] == ([] if historic else [gap])
    assert first["budget"]["queries"] == ([] if historic else [question])
    assert partial["unresolved"] == partial["budget"]["queries"] == []
    assert partial["status"] == "candidate" and partial["claims"] == first["claims"]
    assert empty["status"] == "insufficient_evidence" and empty["claims"] == []
    assert empty["request_id"] == partial["request_id"] == first["request_id"]
    session.refresh_from_db()
    assert model.call_count == 1 and session.results[KEY] == saved
    assert saved["result"]["unresolved"] == [gap] and saved["budget"]["queries"] == [question]


def test_retry_reads_the_receipt_completed_before_lock_acquisition(admin_user, settings):
    session = fixture(admin_user, settings)

    @contextmanager
    def finish_first_execution(session_id):
        with patch("catalog.services.mac_research._owner", owner):
            first = run(session_id, admin_user)
        with owner(session_id) as original:
            yield original
        assert first["status"] == "insufficient_evidence"

    with (patch("catalog.services.mac_research._owner", finish_first_execution),
          patch("catalog.services.retrieval.answer.answer", return_value={"claims": [], "rows": []}) as model):
        run(session.pk, admin_user)
    assert model.call_count == 1


@pytest.mark.parametrize("change", ["canceled", "new_generation"])
def test_request_changed_during_lock_acquisition_never_runs_model(admin_user, settings, change):
    session = fixture(admin_user, settings)

    @contextmanager
    def changed(session_id):
        update = {"generation": session.generation + 1} if change == "new_generation" else {"status": "canceled"}
        DiscoverySearchSession.objects.filter(pk=session_id).update(**update)
        with owner(session_id) as original:
            yield original

    with (patch("catalog.services.mac_research._owner", changed),
          patch("catalog.services.retrieval.answer.answer") as model):
        with pytest.raises(ValidationError):
            run(session.pk, admin_user)
    session.refresh_from_db()
    assert not model.called and KEY not in session.results


def test_replay_of_unverifiable_historical_claims_preserves_the_receipt(admin_user, settings):
    from catalog.services.retrieval.answer import NO_EVIDENCE_MESSAGE

    session = fixture(admin_user, settings)
    with (patch("catalog.services.mac_research._owner", owner),
          patch("catalog.services.retrieval.answer.answer", return_value={"claims": [], "rows": []}) as model):
        run(session.pk, admin_user)
        session.refresh_from_db()
        record = session.results[KEY]
        record["result"].update(status="candidate", references=[{"id": str(uuid4())}],
                                claims=[{"text": "旧判断", "evidence_ids": []}, {"text": "缺少引文"}],
                                unresolved=["旧材料中的疑问", NO_EVIDENCE_MESSAGE])
        record["stages"] = {"answer": {"input_evidence_ids": []}, "gap_plan": {"input_evidence_ids": []}}
        record["budget"] = {"queries": ["旧材料里的关键词"]}
        session.save(update_fields=["results"])
        replay = run(session.pk, admin_user)
    assert replay["claims"] == replay["rows"] == replay["budget"]["queries"] == []
    assert replay["unresolved"] == [NO_EVIDENCE_MESSAGE]
    assert replay["status"] == "insufficient_evidence"
    assert [warning["code"] for warning in replay["warnings"]] == ["sources_changed"]
    session.refresh_from_db()
    assert model.call_count == 1 and session.results[KEY] == record


@pytest.mark.parametrize("change", ["withdraw", "republish"])
def test_research_replay_after_publication_change(reader_user, settings, change):
    from catalog.models import CatalogPublicationRevision
    from catalog.services.retrieval.budget import evidence_key
    from tests.test_discovery_sessions_v308 import fixture_source, make_session

    settings.MAC_INTELLIGENCE_ENABLED = settings.MAC_BOUNDED_RESEARCH_ENABLED = True
    edition, _, _, (doc,) = fixture_source(1)
    generation = doc.generation
    generation.config_snapshot["generation_artifact"] = "synthetic-only"
    generation.save(update_fields=["config_snapshot"])
    session = make_session([doc], owner=reader_user)
    session.versions = {"_identity": {"index_generation": str(generation.pk)}}
    session.save(update_fields=["versions"])
    reference = {"id": str(doc.pk), "source_revision": doc.source_revision}
    claim = {"text": "待核对的结论", "evidence_ids": [evidence_key(reference)]}
    answer = {"claims": [claim], "rows": [reference], "status": "candidate"}
    with (patch("catalog.services.mac_research._owner", owner),
          patch("catalog.services.retrieval.answer.answer", return_value=answer) as model):
        first = run(session.pk, reader_user)
        assert first["claims"] == [claim]
        session.refresh_from_db()
        saved = session.results[KEY]
        if change == "withdraw":
            edition.state = "withdrawn"
            edition.save(update_fields=["state"])
        else:
            previous = edition.active_catalog_revision
            previous.status = CatalogPublicationRevision.Status.SUPERSEDED
            previous.save(update_fields=["status"])
            edition.active_catalog_revision = CatalogPublicationRevision.objects.create(
                edition=edition, revision=2, status="active", metadata_ready=True, fulltext_ready=True,
                reader_asset=previous.reader_asset, document_revision=previous.document_revision,
                snapshot=previous.snapshot, content_fingerprint=uuid4().hex,
            )
            edition.save(update_fields=["active_catalog_revision"])
        replay = run(session.pk, reader_user)
    assert replay["request_id"] == first["request_id"]
    assert replay["rows"] == replay["claims"] == []
    assert replay["status"] == "insufficient_evidence"
    assert "sources_changed" in {notice["code"] for notice in replay["warnings"]}
    session.refresh_from_db()
    assert model.call_count == 1 and session.results[KEY] == saved

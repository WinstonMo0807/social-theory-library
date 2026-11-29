"""Explicit research over an owned search, with receipts in its existing ledger.

This is a separate opt-in research request; it does not change ordinary search
or expose a new frontend operation. Repeating it resumes the same request.
"""
from contextlib import contextmanager
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid5

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog.discovery_models import DiscoverySearchSession
from catalog.models import SemanticIndexVersion
from catalog.services.discovery_sessions import get_session, effective_filters, session_access
from catalog.services.retrieval.budget import BudgetExhausted, evidence_key

KEY = "_mac_research_v1"


@contextmanager
def _owner(session_id):
    if connection.vendor != "postgresql":
        raise ValidationError("持久研究执行要求PostgreSQL会话锁。")
    key = int.from_bytes(sha256(f"stl:research:{session_id}".encode()).digest()[:8], "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [key])
        acquired = cursor.fetchone()[0]
    original = connection.connection
    if not acquired:
        raise ValidationError("同一研究请求已有执行者，请查询原回执。")
    try:
        yield original
    finally:
        if connection.connection is original and not original.closed:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [key])


def run(session_id, actor, *, generation_artifact=None):
    if not settings.MAC_INTELLIGENCE_ENABLED or not settings.MAC_BOUNDED_RESEARCH_ENABLED:
        raise ValidationError("本地有界研究候选尚未启用。")
    actor = get_user_model().objects.get(pk=actor.pk, is_active=True)
    request = SimpleNamespace(user=actor, headers={})
    session = get_session(request, session_id)
    if not session.owner_id or session.owner_id != actor.pk:
        raise PermissionDenied("只能继续本人拥有的研究范围。")
    with _owner(session.pk) as original:
        # Another owner of the lock may have finished this receipt since lookup.
        current = get_session(request, session.pk)
        if current.generation != session.generation:
            raise ValidationError("检索轮次已改变，请刷新后重试。")
        if current.status in {"queued", "running", "canceled"}:
            raise ValidationError("请先完成原检索，取消的检索不能继续研究。")
        return _run_owned(current, actor, original, generation_artifact=generation_artifact)


def _run_owned(session, actor, original, *, generation_artifact=None):
    from catalog.services.discovery_projection import active_generation, validate_discovery_results
    from catalog.services.retrieval.answer import INCOMPLETE_MESSAGE, NO_EVIDENCE_MESSAGE, answer
    from catalog.services.retrieval.locators import attach_locators
    from catalog.services.retrieval.section_recall import rebind_section_references, section_reference
    filters = effective_filters(session)
    allowed = session_access(session, SimpleNamespace(user=actor))
    record = (session.results or {}).get(KEY) or {}
    generation_id = record.get("index_generation") or ((session.versions or {}).get("_identity") or {}).get("index_generation")
    generation = SemanticIndexVersion.discovery_objects.filter(pk=generation_id).first() if generation_id else active_generation()
    if generation is None or not (generation.config_snapshot or {}).get("generation_artifact"):
        raise ValidationError("所固定索引未绑定本地生成模型，不替换旧代次身份。")
    if generation_artifact is not None and (not isinstance(generation_artifact, str)
            or not generation_artifact.startswith("stl-native-") or len(generation_artifact) != 75
            or any(c not in "0123456789abcdef" for c in generation_artifact[11:])):
        raise ValidationError("请使用固定manifest中的完整本地生成artifact。")
    # Generation does not change the existing embedding space. New requests may
    # explicitly pin another generator; existing receipts never change identity.
    original_artifact = generation.config_snapshot["generation_artifact"]
    pinned_artifact = record.get("generation_artifact", original_artifact) if record else (generation_artifact or original_artifact)
    if record and generation_artifact is not None and generation_artifact != pinned_artifact:
        raise ValidationError("原研究回执已固定生成产物，不能在同一请求中替换。")
    request_id = str(uuid5(session.pk, f"native-research:{session.generation}"))
    if record and (record.get("request_id") != request_id or record.get("index_generation") != str(generation.pk)):
        raise ValidationError("研究回执与当前检索版本不一致。")
    record = record or {"request_id": request_id, "contract_version": "stl.mac-intelligence.v1",
                        "index_generation": str(generation.pk), "generation_artifact": pinned_artifact,
                        "status": "running", "stages": {}}

    def guard():
        if connection.connection is not original:
            raise BudgetExhausted("execution_connection_lost")
        user = get_user_model().objects.filter(pk=actor.pk, is_active=True, token_version=actor.token_version).first()
        current = DiscoverySearchSession.objects.filter(pk=session.pk, owner=actor,
            generation=session.generation, expires_at__gt=timezone.now()).exclude(status="canceled").first()
        if user is None or current is None:
            raise BudgetExhausted("owner_or_request_changed")
        # Current access can only narrow the initial request's scope.
        allowed[:] = sorted(set(allowed).intersection(session_access(current, SimpleNamespace(user=user))))
        excluded = set(filters.get("_excluded_edition_ids", [])) | set(effective_filters(current).get("_excluded_edition_ids", []))
        if excluded:
            filters["_excluded_edition_ids"] = sorted(excluded)
        return current

    def persist():
        with transaction.atomic():
            DiscoverySearchSession.objects.select_for_update().get(pk=session.pk)
            current = guard()
            current.results = {**(current.results or {}), KEY: record}
            current.save(update_fields=["results", "updated_at"])

    def save_budget(value):
        record["budget"] = value
        persist()

    def load_stage(stage):
        guard()
        return record["stages"].get(stage)

    def save_stage(stage, result):
        record["stages"][stage] = result
        persist()

    def current_result(value):
        guard()
        references = value.get("references") or []
        pinned = [ref for ref in references if isinstance(ref, dict)
                  and isinstance(ref.get("id"), str) and ref["id"]
                  and isinstance(ref.get("source_revision"), str) and ref["source_revision"]]
        rows = attach_locators(validate_discovery_results("passages", pinned, allowed, filters=filters))
        rebind_section_references(rows, pinned)
        permitted = {evidence_key(row) for row in rows}

        def evidence_visible(keys):
            return isinstance(keys, list) and bool(keys) and all(isinstance(key, str) and key in permitted for key in keys)

        original_claims = value.get("claims") or []
        claims = [claim for claim in original_claims if isinstance(claim, dict) and evidence_visible(claim.get("evidence_ids"))]

        def stage_visible(name):
            stage = (record.get("stages") or {}).get(name)
            return isinstance(stage, dict) and evidence_visible(stage.get("input_evidence_ids"))

        # Model-written gaps and follow-up queries can quote any input in their
        # stage. An older receipt may lack the provenance to display that text.
        unresolved = value.get("unresolved", [])
        if unresolved and not stage_visible("answer"):
            unresolved = [text for text in unresolved if text in (NO_EVIDENCE_MESSAGE, INCOMPLETE_MESSAGE)]
        budget = dict(record.get("budget", {}))
        if budget.get("queries") and not stage_visible("gap_plan"):
            budget["queries"] = []
        status = value.get("status")
        if status == "candidate" and not claims:
            status = "insufficient_evidence"
        warnings = list(value.get("warnings") or [])
        visible_revisions = {(row["id"], row["source_revision"]) for row in rows}
        sources_hidden = (len(pinned) != len(references) or len(claims) != len(original_claims)
                          or any((ref["id"], ref["source_revision"]) not in visible_revisions for ref in pinned))
        if sources_hidden and not any(isinstance(w, dict) and w.get("code") == "sources_changed" for w in warnings):
            warnings.append({"code": "sources_changed", "message": "部分证据无法按原修订核对，相关内容已隐藏。"})
        return {"request_id": request_id, "index_generation": str(generation.pk), "status": status,
                "generation_artifact": pinned_artifact,
                "claims": claims, "unresolved": unresolved, "rows": rows,
                "warnings": warnings,
                "budget": budget, "machine_candidate": True}

    if record.get("status") == "completed":
        return current_result(record["result"])
    persist()
    context = {"generation": generation, "generation_artifact": pinned_artifact,
               "complex_query": True, "is_current": lambda: bool(guard()),
               "persist_budget": save_budget, "load_stage": load_stage, "save_stage": save_stage}
    if record.get("budget"):
        context["request_budget"] = record["budget"]
    value = answer(session.query, filters=filters, access_statuses=allowed, request_context=context)
    guard()
    # Keep authoritative source identities, not another quotation cache.
    record["result"] = {"claims": value.get("claims", []), "unresolved": value.get("unresolved", []),
        "warnings": value.get("warnings", []),
        "status": value.get("status", "insufficient_evidence"),
        "references": [{"id": row["id"], "source_revision": row.get("source_revision", ""), **section_reference(row)} for row in value.get("rows", [])]}
    record["status"] = "completed"
    persist()
    return current_result(record["result"])

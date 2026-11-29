"""Controlled admission of the real published corpus into the existing ledger."""

from __future__ import annotations

from catalog import models as m
from catalog.services.knowledge_sources import current_structure


def _structure_readiness(structure):
    """Separate whole-text coverage from unresolved navigation evidence.

    A book can have complete page-bounded text nodes while a subset of TOC
    headings still needs review.  The candidate pipeline may index that text
    with an explicit warning.  Publication acceptance continues to use the
    stricter mapped-spine gate.
    """
    if structure is None:
        return "missing", ["document_structure_missing"], []
    coverage = structure.coverage or {}
    blockers = []
    warnings = []
    if coverage.get("alignment_gaps") or coverage.get("unmatched_ranges"):
        blockers.append("document_text_coverage_incomplete")
    if not structure.nodes.filter(kind="document").exists() or int(coverage.get("characters") or 0) <= 0:
        blockers.append("document_root_missing")
    if coverage.get("missing_text_pages"):
        warnings.append("blank_page_text_retained")
    if coverage.get("unmapped_headings"):
        warnings.append("document_structure_needs_review")
    if blockers:
        return "blocked", blockers, warnings
    if coverage.get("structure_status") == "mapped":
        return "ready", [], warnings
    return "ready_with_review", [], warnings


def corpus_admission_plan(*, limit: int = 0) -> list[dict]:
    editions = m.Edition.objects.filter(state="published").select_related(
        "work", "active_catalog_revision__document_revision"
    ).order_by("work__title", "pk")
    if limit:
        editions = editions[:limit]
    result = []
    for edition in editions:
        catalog_revision = edition.active_catalog_revision
        revision = catalog_revision.document_revision if catalog_revision else None
        structure = current_structure(revision) if revision else None
        try:
            subscription = edition.knowledge_compilation
        except m.KnowledgeCompilation.DoesNotExist:
            subscription = None
        reasons = []
        warnings = []
        if revision is None:
            reasons.append("active_document_revision_missing")
        else:
            readiness, structure_reasons, structure_warnings = _structure_readiness(structure)
            reasons.extend(structure_reasons)
            warnings.extend(structure_warnings)
        if subscription and subscription.enabled is False:
            warnings.append("subscription_disabled_will_be_reenabled")
        readiness = "missing" if revision is None else readiness
        result.append({
            "edition_id": str(edition.pk),
            "work_id": str(edition.work_id),
            "title": edition.work.title,
            "document_revision_id": str(revision.pk) if revision else None,
            "text_checksum": revision.text_checksum if revision else None,
            "structure_id": str(structure.pk) if structure else None,
            "structure_status": readiness,
            "subscription_id": str(subscription.pk) if subscription else None,
            "latest_run_id": str(subscription.latest_run_id) if subscription and subscription.latest_run_id else None,
            "admissible": not reasons,
            "blockers": reasons,
            "warnings": warnings,
            "publication_gate": "mapped_spine_required",
        })
    return result


def admit_corpus_sources(actor, *, profile_key: str, execution_mode: str = "provider", limit: int = 0) -> list[dict]:
    """Create or resume subscriptions for source-ready editions only.

    The existing ``configure`` service performs permissions, version locking,
    idempotency and task dispatch.  This function only selects the corpus and
    delegates each eligible source to that service.
    """
    from catalog.services.knowledge_compilation import configure
    from ingestion.services.ai_client import AIConfigurationError

    rows = []
    for row in corpus_admission_plan(limit=limit):
        if not row["admissible"]:
            rows.append({**row, "scheduled": False})
            continue
        revision = m.DocumentRevision.objects.get(pk=row["document_revision_id"])
        deferred = False
        try:
            subscription = configure(
                revision,
                actor,
                enabled=True,
                scope={"mode": "whole"},
                profile_key=profile_key,
                execution_mode=execution_mode,
            )
        except AIConfigurationError as exc:
            # Admission must remain durable even when the selected provider is
            # not configured.  Do not synthesize a key or silently switch to a
            # different model.  Keep the subscription enabled and let the
            # normal recovery loop resume it after configuration is supplied.
            subscription = configure(
                revision,
                actor,
                enabled=False,
                scope={"mode": "whole"},
                profile_key=profile_key,
                execution_mode=execution_mode,
            )
            subscription.enabled = True
            subscription.pending_refresh = True
            subscription.next_refresh_at = None
            subscription.refresh_failures = 0
            subscription.last_error = {
                "code": "waiting_configuration",
                "message": str(exc)[:500],
            }
            subscription.save(update_fields=[
                "enabled", "pending_refresh", "next_refresh_at",
                "refresh_failures", "last_error", "updated_at",
            ])
            deferred = True
        rows.append({**row, "scheduled": True, "subscription_id": str(subscription.pk),
                     "run_id": str(subscription.latest_run_id) if subscription.latest_run_id else None,
                     "deferred": deferred})
    return rows

"""Read-only audit/export of real curation receipts; no inferred human review."""
from catalog import models as m
from catalog.services.knowledge_core import require_editor
from catalog.services.knowledge_sources import digest, require_revision_access
from catalog.services.intelligence_social import CODEBOOK_IDENTITY, validate
from ingestion.models import AuditEvent
from rest_framework.exceptions import ValidationError


def inspect_run(run_id, actor):
    require_editor(actor)
    run = m.CurationRun.objects.select_related("document_revision", "created_by").get(pk=run_id)
    require_revision_access(run.document_revision, actor, editorial=True)
    rows = list(run.artifacts.filter(stage=5, unit__startswith="social:").order_by("unit"))
    evidence = []
    for row in rows:
        valid = False
        if row.status == "succeeded" and row.output_hash == digest(row.output):
            validate(row.output, run.document_revision, actor, row.input_manifest["evidence"])
            valid = True
        evidence.append({"artifact_id": str(row.pk), "unit": row.unit, "schema_version": row.schema_version,
            "model_identity": row.model_identity, "usage": row.usage, "elapsed_ms": row.elapsed_ms,
            "status": row.status, "source_schema_valid": valid,
            "processing_status": row.output.get("processing_status"), "semantic_status": row.output.get("semantic_status"),
            "semantic_accuracy": "requires_independent_human_labels", "output_hash": row.output_hash})
    return {"run_id": str(run.pk), "source_revision_id": str(run.document_revision_id), "status": run.status,
        "social_stage_present": bool(rows), "codebook": CODEBOOK_IDENTITY, "artifacts": evidence,
        "model_calls_recorded": sum((row.usage.get("model_calls") or 0) for row in rows),
        "quality_accepted": False, "published_by_inspection": False}


def export_review_events(item_ids, actor, *, export_authorized=False):
    """Export only explicitly authorized, public-source review events.

    Old accepted decisions cannot certify invisible social fields. Training
    records require an authoritative human display-scope/hash attestation.
    No such attestation is fabricated here; an empty eligible set is valid.
    """
    require_editor(actor)
    if export_authorized is not True or not isinstance(item_ids, list) or not 1 <= len(item_ids) <= 200:
        raise ValidationError("导出须明确授权并指定1–200个人审候选。")
    rows, skipped = [], []
    for item in m.ChangeItem.objects.filter(pk__in=item_ids).select_related(
            "changeset__document_revision__asset", "source_artifact").order_by("id"):
        revision = item.changeset.document_revision
        if revision is None or revision.asset.access_status != "public" or not item.reviewed_by_id or not item.reviewed_at:
            skipped.append({"id": str(item.pk), "reason": "no_public_source_or_human_review"})
            continue
        require_revision_access(revision, actor, editorial=True)
        events = AuditEvent.objects.filter(action="intelligence.reviewed", object_id=str(item.changeset_id),
            actor_id=item.reviewed_by_id, after__items__contains=[str(item.pk)]).order_by("-created_at")
        event = events.first()
        if event is None:
            skipped.append({"id": str(item.pk), "reason": "review_receipt_missing"})
            continue
        attestation = (event.after.get("social_review") or {}).get(str(item.pk), {})
        semantic = item.payload.get("social_context")
        covered = set(attestation.get("visible_fields", []))
        required = set(semantic or {})
        eligible = bool(semantic and attestation.get("candidate_hash") == digest(semantic)
            and covered == required and attestation.get("displayed_hash") == digest({k: semantic[k] for k in sorted(covered)})
            and item.decision == "accepted")
        record = {"id": str(item.pk), "review_event_id": str(event.pk), "reviewer_id": str(item.reviewed_by_id),
            "source_revision_id": str(revision.pk), "source_text_hash": revision.text_checksum,
            "decision": item.decision, "decision_note": item.decision_note, "candidate_hash": digest(item.payload),
            "training_eligible": eligible, "export_authorized": True, "private_material": False}
        if eligible:
            # Export only a fully covered social object; no unrelated personal
            # fields or full chapters enter a training pair by convenience.
            record.update(target=semantic, codebook=semantic["codebook"], evidence=item.payload.get("evidence", []))
        else:
            record["reason"] = "social_fields_not_explicitly_displayed_and_reviewed"
        rows.append(record)
    found = {str(row["id"]) for row in rows + skipped}
    skipped += [{"id": str(key), "reason": "not_found"} for key in item_ids if str(key) not in found]
    return {"records": rows, "skipped": skipped, "training_eligible_count": sum(row["training_eligible"] for row in rows),
            "training_started": False, "status": "exported_review_events" if rows else "no_eligible_review_events"}

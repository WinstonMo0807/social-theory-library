"""Read-only candidate checks and immutable local receipts for the original run."""
import hashlib
import json
from pathlib import Path
from uuid import uuid4

RUN_ID = "ed1ac290-c624-4bcd-be87-04b461bca831"
REQUEST_ID = "c35f05de-cdf7-44da-8072-902f28bfa970"
PROFILE_KEY = "stl-candidate-social-20261117"


def write_receipt(lab, label, payload):
    directory = Path(lab) / "c-receipts"
    directory.mkdir(mode=0o700, exist_ok=True)
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, default=str).encode()
    path = directory / f"{label}-{uuid4()}.json"
    with path.open("xb") as stream:
        stream.write(body)
    path.chmod(0o400)
    return {"path": str(path), "sha256": hashlib.sha256(body).hexdigest()}


def inspect_state(config):
    from django.conf import settings
    from django.db import connection, transaction
    from django.contrib.auth import get_user_model
    from catalog import models as m
    from common.ai_runtime import current_profile_document
    from common.capabilities import Capability, has_capability
    from catalog.services.document_intelligence import document_text_checksum
    from catalog.services.knowledge_sources import require_revision_access, digest
    from catalog.relation_source_anchor import valid_locator
    if str(settings.DATABASES["default"]["NAME"]) != "stl_candidate":
        raise ValueError("Candidate database required")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
        actor = get_user_model().objects.get(pk=config["actor_id"])
        if not actor.is_active or actor.token_version != config["token_version"]:
            raise ValueError("Candidate actor identity changed")
        capabilities = {name: has_capability(actor, getattr(Capability, name))
                        for name in ("VIEW_EVIDENCE", "EDIT_DRAFT_AUTHORITY")}
        if not all(capabilities.values()):
            raise ValueError("Candidate actor no longer has the required scope")
        run = m.CurationRun.objects.select_related("document_revision__asset__edition").get(pk=RUN_ID)
        if (str(run.request_id) != REQUEST_ID or str(run.created_by_id) != str(actor.pk)
                or run.profile_key != PROFILE_KEY or run.scope != {"mode": "pages", "start": 50, "end": 50}):
            raise ValueError("Original run identity or scope changed; do not recreate it")
        profile_document = current_profile_document()
        profile = next((row for row in profile_document["profiles"] if row["key"] == PROFILE_KEY), None)
        if profile is None:
            raise ValueError("Original profile missing; do not recreate it")
        sources = []
        for revision in m.DocumentRevision.objects.select_related("asset__edition__work").filter(
                asset__edition__work_id__in=config["allowed_work_ids"], is_active=True,
                asset__kind="normalized", asset__is_current=True).order_by("asset__edition__work_id"):
            require_revision_access(revision, actor, editorial=True)
            asset = revision.asset
            snapshots = list(revision.page_snapshots.values("page_number", "text", "content_hash"))
            sample = m.EvidenceSpan.objects.filter(document_revision=revision, is_stale=False).select_related("page").first()
            checks = {"file_ready": asset.status == "ready" and asset.validation_status == "valid",
                "selected_access": asset.access_status in {"public", "registered"},
                "file_checksum_matches": revision.source_checksum == asset.sha256,
                "current_text_checksum_matches": document_text_checksum(asset) == revision.text_checksum,
                "snapshots_valid": bool(snapshots) and all(digest(row["text"]) == row["content_hash"] for row in snapshots),
                "sample_locator_valid": bool(sample and valid_locator(sample, revision.pk))}
            sources.append({"work_id": str(asset.edition.work_id), "edition_id": str(asset.edition_id),
                "revision_id": str(revision.pk), "access_status": asset.access_status,
                "text_checksum": revision.text_checksum, "snapshot_count": len(snapshots), "checks": checks})
        if (set(config["allowed_work_ids"]) != {row["work_id"] for row in sources}
                or str(run.document_revision_id) not in {row["revision_id"] for row in sources}
                or not all(all(row["checks"].values()) for row in sources)):
            raise ValueError("Selected source permission/version check failed; preserve receipts and stop")
        payload = {"kind": "read_only_candidate_state", "run_record": m.CurationRun.objects.filter(pk=run.pk).values().get(),
            "artifacts": list(run.artifacts.order_by("stage", "unit").values()), "profile": profile,
            "profile_document": profile_document,
            "sources": sources, "actor": {"id": str(actor.pk), "token_version": actor.token_version, "capabilities": capabilities},
            "review_boundary": {"social_review_status": "pending", "social_visible_fields": [],
                                "human_review_attestation": False, "training_eligible": False}}
    return run, payload

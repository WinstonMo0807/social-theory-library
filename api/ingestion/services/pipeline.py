from contextlib import contextmanager
from pathlib import Path
import re
import socket

from django.conf import settings
from django.core.files import File
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.text import slugify

from catalog.models import (
    Asset,
    Contribution,
    Edition,
    OcrStatus,
    OrganizationContribution,
    Page,
    PageLabelStatus,
    PublicationState,
    SemanticIndexStatus,
    Work,
)
from distribution.models import CloudObject, CloudProvider
from distribution.services import cloud_budget_allows_new_publication
from distribution.tasks import sync_cloud_object
from catalog.services.covers import generate_cover_candidates, generate_recommendation_image
from catalog.services.document_intelligence import best_effort_native_extraction
from catalog.services.edition_file_intake import prepare_reader_input, staged_file, workspace_file
from catalog.services.front_matter_intelligence import run_front_matter_intelligence
from catalog.services.semantic_indexing import queue_semantic_job, remove_semantic_asset
from catalog.services.publication_places import detect_publication_places
from catalog.services.theory_suggestions import generate_theory_review_tasks
from ingestion.models import (
    AuditEvent,
    FieldLock,
    MetadataCandidate,
    ProcessingAttempt,
    UploadBatch,
    UploadItem,
)

from .ai_metadata import metadata_candidates_from_ai
from .candidate_store import persist_metadata_candidates
from .catalog_reconciliation import effective_catalog_reconciliation, find_catalog_match, normalize_doi, normalize_isbn
from .extract import extract_native_pages, ocr_required_page_indexes, persist_pages
from .ocr_detection import OCR_DETECTION_VERSION, auto_excluded_indexes
from .files import (
    canonical_pdf_filename,
    is_pdf,
    materialize_field_file,
    rename_normalized_asset,
    sha256_file,
    SourceFileMissing,
    validate_pdf_structure,
)
from .indexing import index_asset, remove_asset_from_index
from .metadata import (
    Candidate,
    extract_local_candidates,
    extract_text_candidates,
    overall_confidence,
    select_best,
)
from .reconciliation import persist_resolution_candidates
from .publication import PublicationBlocked, publication_readiness, publish_edition
from .processing import queue_external_enrichment_job, queue_ocr_job, queue_page_label_job
from .prerequisites import (
    InitialIngestionPrerequisiteNotReady,
    initial_ingestion_block_message,
    initial_ingestion_block_reason,
    is_r2_pre_import_block,
)
from .taxonomy import controlled_vocabulary_candidates, suggest_relations
from .workflow import idempotency_key_for_stage, legacy_workflow_state, transition_upload_item
from .execution_guard import assert_execution_current, UploadExecutionLost


class DuplicateDocument(RuntimeError):
    def __init__(self, asset: Asset):
        self.asset = asset
        super().__init__(f"该 PDF 已作为馆藏文件存在：{asset.edition.work.title}")


def _batch_asset_access_status(batch: UploadBatch) -> str:
    return {
        UploadBatch.AccessPolicy.PUBLIC: Asset.AccessStatus.PUBLIC,
        UploadBatch.AccessPolicy.REGISTERED: Asset.AccessStatus.REGISTERED,
        UploadBatch.AccessPolicy.RESTRICTED: Asset.AccessStatus.RESTRICTED,
    }[batch.access_policy]


@contextmanager
def processing_attempt(
    item: UploadItem,
    stage: str,
    *,
    reuse_completed: bool = True,
):
    assert_execution_current(item.pk)
    attempt_number = item.attempts.filter(stage=stage).count() + 1
    input_fingerprint = item.sha256 or item.processing_token or str(item.id)
    idempotency_key = idempotency_key_for_stage(item, stage, input_fingerprint)
    attempt, created = ProcessingAttempt.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={
            "upload_item": item,
            "stage": stage,
            "attempt_number": attempt_number,
            "worker_id": socket.gethostname(),
            "input_fingerprint": input_fingerprint,
        },
    )
    reusable = (
        not created
        and reuse_completed
        and attempt.status == "completed"
        and attempt.invalidated_at is None
    )
    attempt._should_run = not reusable
    if reusable:
        yield attempt
        return
    if not created:
        attempt.status = "started"
        attempt.attempt_number = attempt_number
        attempt.worker_id = socket.gethostname()
        attempt.error_code = ""
        attempt.error_message = ""
        attempt.error_kind = ""
        attempt.started_at = timezone.now()
        attempt.finished_at = None
        attempt.invalidated_at = None
        attempt.output_summary = {}
        attempt.save(
            update_fields=[
                "status",
                "attempt_number",
                "worker_id",
                "error_code",
                "error_message",
                "error_kind",
                "started_at",
                "finished_at",
                "invalidated_at",
                "output_summary",
                "updated_at",
            ]
        )
    try:
        yield attempt
        assert_execution_current(item.pk)
    except UploadExecutionLost:
        raise
    except Exception as exc:
        attempt.status = "failed"
        attempt.error_code = exc.__class__.__name__
        attempt.error_message = str(exc)[:4000]
        attempt.finished_at = timezone.now()
        attempt.save(
            update_fields=[
                "status",
                "error_code",
                "error_message",
                "finished_at",
                "updated_at",
            ]
        )
        raise
    else:
        attempt.status = "completed"
        attempt.finished_at = timezone.now()
        attempt.save(update_fields=["status", "finished_at", "updated_at"])


class ProcessingCancelled(Exception):
    """Raised when an administrator removed an item while a worker still held it."""


def set_stage(item: UploadItem, status: str, progress: int) -> None:
    assert_execution_current(item.pk)
    current = UploadItem.objects.filter(pk=item.pk).values(
        "status",
        "dispatch_task_id",
    ).first()
    if current and current["status"] == UploadItem.Status.DELETED:
        item.status = UploadItem.Status.DELETED
        raise ProcessingCancelled
    if (
        current
        and item.dispatch_task_id
        and current["dispatch_task_id"]
        and item.dispatch_task_id != current["dispatch_task_id"]
    ):
        # Recovery assigns a new durable task token. An older worker that
        # resumes after being considered stalled must stop before the next
        # stage instead of writing over the recovered execution.
        raise ProcessingCancelled
    target_workflow = legacy_workflow_state(status)
    transition_upload_item(
        item,
        target_workflow,
        actor=item.batch.created_by,
        reason=f"处理阶段进入 {status}",
        correlation_id=item.dispatch_task_id,
    )
    item.status = status
    item.stage_progress = progress
    item.error_code = ""
    item.error_message = ""
    item.save(
        update_fields=[
            "status",
            "stage_progress",
            "error_code",
            "error_message",
            "updated_at",
        ]
    )


def refresh_batch(batch: UploadBatch) -> None:
    total = batch.items.count()
    expected = max(batch.expected_count, total)
    completed = batch.items.filter(
        status__in=[
            UploadItem.Status.PUBLISHED,
            UploadItem.Status.READY,
            UploadItem.Status.WITHDRAWN,
            UploadItem.Status.DELETED,
        ]
    ).count()
    failed = batch.items.filter(status__in=[UploadItem.Status.FAILED, UploadItem.Status.NEEDS_REVIEW]).count()
    if total < expected or completed + failed < total:
        status_value = UploadBatch.Status.PROCESSING
    elif failed == 0:
        status_value = UploadBatch.Status.COMPLETED
    elif completed == 0:
        status_value = UploadBatch.Status.FAILED
    else:
        status_value = UploadBatch.Status.PARTIAL
    UploadBatch.objects.filter(pk=batch.pk).update(
        expected_count=expected,
        completed_count=completed,
        failed_count=failed,
        status=status_value,
        updated_at=timezone.now(),
    )


def _unique_slug(model, value: str, fallback: str, field_name: str = "slug") -> str:
    base = slugify(value)[:120] or fallback
    slug = base
    suffix = 1
    while model.objects.filter(**{field_name: slug}).exists():
        suffix += 1
        slug = f"{base}-{suffix}"
    return slug


def _persist_candidates(item: UploadItem, candidates: list[Candidate], selected: dict) -> None:
    persist_metadata_candidates(item, candidates, selected)


def _reload_candidates(item: UploadItem) -> list[Candidate]:
    """Rehydrate accepted/proposed candidates when a completed stage is reused."""

    return [
        Candidate(
            field_name=row.field_name,
            value=row.value,
            source=row.source,
            confidence=row.confidence,
            evidence=dict(row.evidence or {}),
        )
        for row in item.metadata_candidates.exclude(
            lifecycle__in=[
                MetadataCandidate.Lifecycle.REJECTED,
                MetadataCandidate.Lifecycle.SUPERSEDED,
            ]
        ).order_by("field_name", "-confidence", "created_at")
    ]


def _propose_people(
    item: UploadItem,
    names: list[str],
    *,
    role: str = Contribution.Role.AUTHOR,
) -> int:
    """Generate role-aware choices without creating or publishing Person rows."""

    count = 0
    for name in names:
        count += len(
            persist_resolution_candidates(
                item,
                target_type="person",
                source_name=str(name),
                supporting_properties={
                    "research_field": f"contributors.{role}s",
                    "contribution_role": role,
                    "candidate_group": "in_library_evidence",
                },
            )
        )
    return count


@transaction.atomic
def _create_or_update_catalog(item: UploadItem, selected: dict, candidates: list[Candidate], first_text: str):
    reused_existing_edition = False
    reused_existing_work = False
    reconciliation = dict((item.preflight_summary or {}).get("catalog_reconciliation") or {})
    reconciliation_mode = str(reconciliation.get("mode") or "")
    if item.edition_id:
        edition = Edition.objects.select_for_update().select_related("work").get(pk=item.edition_id)
        work = edition.work
        reconciliation = effective_catalog_reconciliation(item, edition=edition)
        reconciliation_mode = str(reconciliation.get("mode") or "")
        if (
            item.replacement_of_asset_id
            or item.batch.source == "edition-supplement"
            or reconciliation_mode == "existing_edition"
            or edition.state in {PublicationState.PUBLISHED, PublicationState.WITHDRAWN}
        ):
            # Extraction may continue to add auditable candidates, but an
            # existing or published canonical edition is changed only through
            # the editor/revision workflow.
            if not edition.canonical_filename:
                # A manual record may receive its first PDF before any form
                # save has generated the operational filename. Derive only
                # this filename from existing values; never adopt extraction
                # candidates or replace human locks to make the copy work.
                authors = list(edition.contributions.filter(role=Contribution.Role.AUTHOR, approved=True)
                               .order_by("order", "created_at").values_list("person__preferred_name", flat=True))
                edition.canonical_filename = canonical_pdf_filename(work.title, authors, edition.publication_year)
                edition.save(update_fields=["canonical_filename", "updated_at"])
            return edition
        reused_existing_work = reconciliation_mode == "existing_work"
    else:
        title = str(selected.get("title", "")).strip()
        if title:
            persist_resolution_candidates(
                item,
                target_type="work",
                source_name=title,
            )
        catalog_match = find_catalog_match(selected)
        if catalog_match.mode == "existing_edition" and catalog_match.edition is not None:
            edition = Edition.objects.select_for_update().select_related("work").get(
                pk=catalog_match.edition.pk
            )
            work = edition.work
            reused_existing_edition = True
        elif catalog_match.mode == "existing_work" and catalog_match.work is not None:
            work = Work.objects.select_for_update().get(pk=catalog_match.work.pk)
            edition = Edition.objects.create(work=work)
            reused_existing_work = True
        else:
            work = Work.objects.create(
                document_type=selected.get("document_type", "book"),
                title=title,
                normalized_title=title.casefold(),
            )
            edition = Edition.objects.create(work=work)
        item.edition = edition
        item.preflight_summary = {
            **(item.preflight_summary or {}),
            "catalog_reconciliation": {
                "mode": catalog_match.mode,
                "work_id": str(work.id),
                "edition_id": str(edition.id),
                "confidence": catalog_match.confidence,
                "reasons": list(catalog_match.reasons),
                "conflicts": list(catalog_match.conflicts),
                "requires_review": catalog_match.mode == "ambiguous",
            },
        }
        item.save(update_fields=["edition", "preflight_summary", "updated_at"])

    if reused_existing_edition:
        return edition

    locked_fields = set(edition.field_locks.values_list("field_name", flat=True))
    work_field_map = {
        "title": "title",
        "subtitle": "subtitle",
        "original_title": "original_title",
        "uniform_title": "uniform_title",
        "canonical_title": "uniform_title",
        "document_type": "document_type",
        "language": "language",
        "original_language": "original_language",
        "abstract": "abstract",
    }
    if not reused_existing_work:
        for source_name, model_name in work_field_map.items():
            if source_name not in locked_fields and selected.get(source_name) not in (None, ""):
                setattr(work, model_name, str(selected[source_name]).strip())
        if "first_publication_date" not in locked_fields and selected.get("first_publication_date"):
            first_date = selected["first_publication_date"]
            if isinstance(first_date, str):
                first_date = parse_date(first_date)
            if first_date is not None:
                work.first_publication_date = first_date
        work.save()

    field_map = {
        "version_label": "version_label",
        "edition_statement": "version_label",
        "publication_date": "publication_date",
        "publication_year": "publication_year",
        "publisher": "publisher",
        "publication_place": "publication_place",
        "journal_title": "journal_title",
        "volume": "volume",
        "issue": "issue",
        "page_range": "page_range",
        "degree_institution": "degree_institution",
        "degree_type": "degree_type",
        "report_institution": "report_institution",
        "isbn": "isbn",
        "isbn10": "isbn10",
        "isbn13": "isbn13",
        "doi": "doi",
        "series": "series",
        "extent": "extent",
        "responsibility_statement": "responsibility_statement",
    }
    for source_name, model_name in field_map.items():
        if source_name not in locked_fields and selected.get(source_name) not in (None, ""):
            value = selected[source_name]
            if source_name == "publication_date" and isinstance(value, str):
                value = parse_date(value)
            if value is not None:
                setattr(edition, model_name, value)
    if edition.publication_date:
        edition.publication_year = edition.publication_date.year
    normalized_isbn = normalize_isbn(selected.get("isbn"))
    if "isbn" not in locked_fields and normalized_isbn:
        if len(normalized_isbn) == 10:
            edition.isbn10 = normalized_isbn
        elif len(normalized_isbn) == 13:
            edition.isbn13 = normalized_isbn
    if "doi" not in locked_fields and selected.get("doi"):
        edition.doi = normalize_doi(selected["doi"])
    edition.metadata_confidence = max(
        edition.metadata_confidence,
        overall_confidence(candidates, selected),
    )
    if not edition.public_slug:
        edition.public_slug = _unique_slug(
            Edition,
            work.title,
            f"work-{str(edition.id)[:8]}",
            field_name="public_slug",
        )
    if "authors" not in locked_fields:
        _propose_people(item, selected.get("authors", []), role=Contribution.Role.AUTHOR)
    if "translators" not in locked_fields:
        _propose_people(item, selected.get("translators", []), role=Contribution.Role.TRANSLATOR)
    if "publisher" not in locked_fields and selected.get("publisher"):
        persist_resolution_candidates(
            item,
            target_type="publisher",
            source_name=str(selected["publisher"]),
        )
    if "degree_institution" not in locked_fields and selected.get("degree_institution"):
        persist_resolution_candidates(
            item,
            target_type="organization",
            source_name=str(selected["degree_institution"]),
            supporting_properties={
                "organization_role": OrganizationContribution.Role.DEGREE_GRANTING,
                "organization_type": "university",
            },
        )
    if "report_institution" not in locked_fields and selected.get("report_institution"):
        persist_resolution_candidates(
            item,
            target_type="organization",
            source_name=str(selected["report_institution"]),
            supporting_properties={
                "organization_role": OrganizationContribution.Role.REPORT_ISSUER,
                "organization_type": "research_institute",
            },
        )
    people = [
        contribution.person
        for contribution in edition.contributions.filter(
            role=Contribution.Role.AUTHOR,
            approved=True,
        )
        .select_related("person")
        .order_by("order")
    ]
    author_names = [person.preferred_name for person in people]
    if not author_names:
        author_names = [
            " ".join(str(name).split()).strip()
            for name in selected.get("authors", [])
            if " ".join(str(name).split()).strip()
        ]
    edition.canonical_filename = canonical_pdf_filename(
        work.title,
        author_names,
        edition.publication_year,
    )
    edition.citation_data = {
        "id": str(edition.id),
        "type": {
            "book": "book",
            "journal_article": "article-journal",
            "thesis": "thesis",
            "report": "report",
            "journal_issue": "periodical",
            "chapter": "chapter",
            "other": "document",
        }.get(work.document_type, "book"),
        "title": work.title,
        "author": [{"literal": name} for name in author_names],
        "issued": {"date-parts": [[edition.publication_year]]} if edition.publication_year else {},
        "publisher": edition.publisher,
        "container-title": edition.container_title or edition.journal_title,
        "volume": edition.volume,
        "issue": edition.issue,
        "page": edition.page_range,
        "DOI": edition.doi,
        "ISBN": edition.isbn,
    }
    edition.save()
    if not item.replacement_of_asset_id:
        suggest_relations(
            work,
            f"{work.title}\n{first_text[:20000]}",
            upload_item=item,
        )
    return edition


def _copy_asset(item: UploadItem, edition: Edition, kind: str, filename: str) -> Asset:
    assert_execution_current(item.pk)
    staged = workspace_file(item)
    if staged and kind == Asset.Kind.ORIGINAL:
        return edition.assets.get(pk=staged["original_asset_id"], kind=Asset.Kind.ORIGINAL,
                                  sha256=staged["original_sha256"])
    existing = edition.assets.filter(kind=kind, sha256=item.sha256, text_revision=0).first()
    if existing:
        if staged and str(existing.source_asset_id) != staged["original_asset_id"]:
            raise ValueError("相同阅读副本已存在，请核对已有文件；原件保留。")
        if staged and not existing.file:
            with item.file.open("rb") as source:
                existing.file.save(f"{existing.pk}{Path(filename).suffix}", File(source), save=True)
        return existing
    intake_supplement = (item.preflight_summary or {}).get("intake_identity", {}).get("mode") == "use_edition"
    is_replacement = bool(item.replacement_of_asset_id) or intake_supplement
    if staged:
        version = staged["version"]
    elif is_replacement:
        if item.asset_id:
            version = item.asset.version
        else:
            latest = edition.assets.order_by("-version").values_list("version", flat=True).first()
            version = (latest or 0) + 1
    else:
        version = 1
    asset = Asset(
        edition=edition,
        kind=kind,
        sha256=item.sha256,
        byte_size=item.byte_size,
        status=Asset.Status.PROCESSING,
        processor="immutable-upload-copy",
        processor_version="1",
        is_current=not is_replacement and not staged,
        version=version,
        access_status=_batch_asset_access_status(item.batch),
        original_filename=(Path(item.source_filename).stem + ".pdf") if staged and kind == Asset.Kind.NORMALIZED else item.source_filename,
        mime_type="application/pdf",
        source_asset_id=staged.get("original_asset_id") if staged else None,
        rights_note=edition.assets.get(pk=staged["original_asset_id"]).rights_note if staged else "",
    )
    if staged:
        # Reserve the globally unique digest before writing a storage object.
        try:
            with transaction.atomic():
                asset.save()
        except IntegrityError as error:
            if Asset.objects.filter(kind=kind, sha256=item.sha256, text_revision=0).exists():
                raise ValueError("相同阅读副本已存在，未改绑文件；原件保留。") from error
            raise
    with item.file.open("rb") as source:
        # Display names remain in original_filename; storage components must fit
        # Linux's byte limit even when the source name contains long CJK text.
        asset.file.save(f"{asset.pk}{Path(filename).suffix}", File(source), save=False)
    asset.save()
    return asset


def _ensure_cloud_copy(item: UploadItem, asset: Asset) -> bool:
    assert_execution_current(item.pk)
    if not settings.REQUIRE_CLOUD_FOR_PUBLICATION:
        return True
    ready = asset.cloud_objects.filter(status=CloudObject.Status.READY).exists()
    if ready:
        return True
    provider = CloudProvider.objects.filter(enabled=True, is_default=True).first()
    if provider is None:
        raise PublicationBlocked(["未配置可用的默认云对象存储"])
    if not cloud_budget_allows_new_publication(provider):
        raise PublicationBlocked(["云端月度预算保护已阻止新的公开同步"])
    cloud_object, _ = CloudObject.objects.get_or_create(
        asset=asset,
        provider=provider,
        object_key=(
            f"published/{asset.edition_id}/v{asset.version}/"
            f"{asset.edition.canonical_filename or asset.original_filename}"
        ),
        defaults={
            "sha256": asset.sha256,
            "byte_size": asset.byte_size,
        },
    )
    if cloud_object.status != CloudObject.Status.READY:
        set_stage(item, UploadItem.Status.SYNCING_CLOUD, 92)
        transaction.on_commit(
            lambda: sync_cloud_object.apply_async(
                args=[str(cloud_object.id)],
                ignore_result=True,
            )
        )
        return False
    return True


def _replacement_readiness(item: UploadItem, normalized: Asset) -> list[str]:
    asset_reasons = {
        "规范阅读文件未就绪",
        "逐页文本未就绪",
        "云端阅读副本未就绪",
    }
    reasons = [
        reason
        for reason in publication_readiness(
            item.edition,
            allow_low_confidence=True,
        )
        if reason not in asset_reasons
    ]
    if item.edition.state != PublicationState.PUBLISHED:
        reasons.append("仅已发布文献可以替换 PDF")
    if normalized.status != Asset.Status.READY:
        reasons.append("新规范阅读文件未就绪")
    elif normalized.page_count == 0 or not normalized.pages.exists():
        reasons.append("新文件逐页文本未就绪")
    if settings.REQUIRE_CLOUD_FOR_PUBLICATION and not normalized.cloud_objects.filter(
        status=CloudObject.Status.READY
    ).exists():
        reasons.append("新文件云端阅读副本未就绪")
    return reasons


@transaction.atomic
def _finalize_item_publication(item: UploadItem, normalized: Asset) -> dict:
    assert_execution_current(item.pk)
    if item.replacement_of_asset_id:
        reasons = _replacement_readiness(item, normalized)
        if reasons:
            raise PublicationBlocked(reasons)
        from catalog.models import KnowledgePublicationEvent
        from catalog.services.knowledge_publication import create_catalog_publication_event

        event = create_catalog_publication_event(
            item.edition,
            event_type=KnowledgePublicationEvent.EventType.CATALOG_UPDATED,
            changed_fields=["asset", "document_revision"],
            content_asset_id=normalized.pk,
            actor=item.batch.created_by,
            idempotency_key=f"upload-item:{item.id}:replacement",
            provenance={"replacement_of_asset_id": str(item.replacement_of_asset_id)},
        )
        item.status = UploadItem.Status.PUBLISHED
        item.stage_progress = 100
        item.save(update_fields=["status", "stage_progress", "updated_at"])
        return {"knowledge_event_id": str(event.pk), "replacement": True}

    was_manually_reviewed = item.edition.field_locks.exists()
    reasons = publication_readiness(
        item.edition,
        allow_low_confidence=was_manually_reviewed,
    )
    if reasons:
        raise PublicationBlocked(reasons)
    publish_edition(
            item.edition,
            actor=item.batch.created_by,
            idempotency_key=f"upload-item:{item.id}:publish",
            allow_low_confidence=was_manually_reviewed,
    )
    item.status = UploadItem.Status.PUBLISHED
    item.stage_progress = 100
    item.save(update_fields=["status", "stage_progress", "updated_at"])
    return {"publication": "processing", "replacement": False}


def resume_reviewed_item_publication(item_id: str) -> UploadItem:
    """Continue at indexing after a human metadata review.

    Human corrections and field locks are already committed before this runs.
    A search, storage, or broker failure must therefore remain a retryable
    processing failure instead of rolling those corrections back.
    """
    item = UploadItem.objects.select_related(
        "batch",
        "edition__work",
        "replacement_of_asset",
    ).get(pk=item_id)
    if staged_file(item):
        return run_pipeline(item_id)
    if item.edition_id is None:
        item.status = UploadItem.Status.NEEDS_REVIEW
        item.error_code = "missing_edition"
        item.error_message = "文献记录尚未建立。"
        item.save(update_fields=["status", "error_code", "error_message", "updated_at"])
        transition_upload_item(
            item,
            UploadItem.WorkflowState.NEEDS_REVIEW,
            actor=item.batch.created_by,
            reason="复核续跑缺少书目版本",
            force=True,
        )
        refresh_batch(item.batch)
        return item
    if item.status in {UploadItem.Status.PUBLISHED, UploadItem.Status.DELETED}:
        return item

    normalized = item.edition.assets.filter(
        kind=Asset.Kind.NORMALIZED,
        status=Asset.Status.READY,
        is_current=True,
    ).first()
    if normalized is None:
        item.status = UploadItem.Status.NEEDS_REVIEW
        item.error_code = "missing_normalized_asset"
        item.error_message = "规范阅读文件未就绪。"
        item.save(update_fields=["status", "error_code", "error_message", "updated_at"])
        transition_upload_item(
            item,
            UploadItem.WorkflowState.NEEDS_REVIEW,
            actor=item.batch.created_by,
            reason="复核续跑缺少规范阅读文件",
            force=True,
        )
        refresh_batch(item.batch)
        return item

    try:
        set_stage(item, UploadItem.Status.INDEXING, 82)
        with processing_attempt(item, "review_reindex") as attempt:
            if attempt.should_run:
                if (
                    item.edition.state != PublicationState.PUBLISHED
                    and not normalized.cloud_objects.exists()
                    and normalized.file.storage.exists(normalized.file.name)
                ):
                    rename_normalized_asset(
                        normalized,
                        item.edition.canonical_filename,
                    )
                result = index_asset(normalized, is_public=False)
                attempt.output_summary = result
                attempt.save(update_fields=["output_summary", "updated_at"])
            item.edition.search_indexed_at = timezone.now()
            item.edition.save(update_fields=["search_indexed_at", "updated_at"])

        set_stage(item, UploadItem.Status.READY, 90)
        if not _ensure_cloud_copy(item, normalized):
            return UploadItem.objects.get(pk=item.pk)
        item.status = UploadItem.Status.READY
        item.stage_progress = 100
        item.save(update_fields=["status", "stage_progress", "updated_at"])
        if item.edition.ocr_status in {OcrStatus.NOT_REQUIRED, OcrStatus.SUCCEEDED}:
            queue_semantic_job(normalized, force=True, actor=item.batch.created_by)
        return item
    except ProcessingCancelled:
        return UploadItem.objects.get(pk=item.pk)
    except PublicationBlocked as exc:
        item.status = UploadItem.Status.NEEDS_REVIEW
        item.error_code = "PublicationBlocked"
        item.error_message = str(exc)
        item.save(update_fields=["status", "error_code", "error_message", "updated_at"])
        transition_upload_item(
            item,
            UploadItem.WorkflowState.NEEDS_REVIEW,
            actor=item.batch.created_by,
            reason="复核续跑被发布检查阻断",
            force=True,
        )
        return item
    except Exception as exc:
        item.status = UploadItem.Status.FAILED
        item.error_code = exc.__class__.__name__
        item.error_message = str(exc)[:4000]
        item.retry_count += 1
        item.save(
            update_fields=[
                "status",
                "error_code",
                "error_message",
                "retry_count",
                "updated_at",
            ]
        )
        transition_upload_item(
            item,
            UploadItem.WorkflowState.FAILED,
            actor=item.batch.created_by,
            reason=f"复核续跑失败：{item.error_code}",
            force=True,
        )
        raise
    finally:
        refresh_batch(item.batch)


def prepare_early_cover_candidates(item, asset):
    """Optional local previews precede AI, whole-document extraction and OCR."""
    try:
        with processing_attempt(item, "cover_detection", reuse_completed=False) as attempt:
            options = generate_cover_candidates(asset, auto_select=False)
            attempt.output_summary = {"candidate_count": len(options), "auto_selected": False,
                                      "method": "local_pdf_layout", "before_fulltext": True,
                                      "asset_id": str(asset.pk), "source_checksum": asset.sha256}
            attempt.save(update_fields=["output_summary", "updated_at"])
    except Exception:
        # processing_attempt retained the actual failure. A missing cover is
        # never a publication prerequisite; the editor offers a safe retry.
        return False
    return True


def _run_staged_file_pipeline(item: UploadItem, source_path: Path) -> UploadItem:
    """Prepare an independent reader file without applying catalog suggestions."""
    from catalog.services.document_intelligence import document_asset_is_published

    edition = Edition.objects.select_related("work").get(pk=item.edition_id)
    set_stage(item, UploadItem.Status.EXTRACTING, 25)
    with processing_attempt(item, "asset"):
        original = _copy_asset(item, edition, Asset.Kind.ORIGINAL, item.source_filename)
        normalized = _copy_asset(item, edition, Asset.Kind.NORMALIZED, Path(item.source_filename).stem + ".pdf")
    if normalized.is_current or document_asset_is_published(normalized):
        # A delayed retry must never reparse an adopted historical snapshot.
        set_stage(item, UploadItem.Status.READY, 100)
        return item
    with processing_attempt(item, "text_extraction", reuse_completed=False) as attempt:
        pages, _ = extract_native_pages(source_path)
        detected = ocr_required_page_indexes(pages)
        strategy = item.batch.ocr_strategy
        targets = detected
        decision = "required" if detected else "not_required"
        if strategy == UploadBatch.OcrStrategy.SKIP:
            targets = []
            decision = "skipped" if detected else "not_required"
        elif strategy == UploadBatch.OcrStrategy.FORCE:
            targets = [page.index for page in pages]
            decision = "forced"
        reasons: dict[str, int] = {}
        for page in pages:
            for reason in page.ocr_reasons:
                reasons[reason] = reasons.get(reason, 0) + 1
        # Recheck generation and publication under the same lock as page writes.
        with transaction.atomic():
            Edition.objects.select_for_update().get(pk=edition.pk)
            current = UploadItem.objects.select_for_update().get(pk=item.pk)
            if current.status in {UploadItem.Status.DELETED, UploadItem.Status.WITHDRAWN} or current.dispatch_task_id != item.dispatch_task_id:
                raise ProcessingCancelled("文件任务已停止。")
            normalized = Asset.objects.select_for_update(nowait=True).get(pk=normalized.pk)
            if not normalized.is_current and not document_asset_is_published(normalized):
                persist_pages(normalized, pages)
                normalized.page_count = len(pages)
                normalized.extraction_method = "pending_ocr" if targets else "ocr_disabled" if detected else "embedded"
                normalized.status, normalized.validation_status = Asset.Status.READY, Asset.ValidationStatus.VALID
                normalized.validation_details = {**(normalized.validation_details or {}), "page_count": len(pages),
                    "sha256": normalized.sha256, "validated_at": timezone.now().isoformat(), "staged_file": True,
                    "ocr_required_page_indexes": targets, "ocr_detected_page_indexes": detected, "ocr_reason_counts": reasons,
                    "ocr_auto_excluded_page_indexes": auto_excluded_indexes(pages),
                    "ocr_strategy": strategy, "ocr_detection_version": OCR_DETECTION_VERSION}
                normalized.save(update_fields=["page_count", "extraction_method", "status", "validation_status", "validation_details", "updated_at"])
                intelligence = best_effort_native_extraction(normalized, actor=item.batch.created_by,
                                                            schedule_claims=False, schedule_outline=False)
                if intelligence.get("status") != "ready":
                    raise ValueError("阅读副本文档解析尚未完成，原件保留；请重试处理。")
                original.page_count = len(pages) if workspace_file(item).get("extension") == "pdf" else 0
                original.status, original.validation_status = Asset.Status.READY, Asset.ValidationStatus.VALID
                original.validation_details = {**(original.validation_details or {}), "derived_page_count": len(pages),
                    "reader_asset_id": str(normalized.pk), "sha256": original.sha256, "validated_at": timezone.now().isoformat()}
                original.save(update_fields=["page_count", "status", "validation_status", "validation_details", "updated_at"])
            item.preflight_summary = {**item.preflight_summary, "page_count": len(pages),
                "text_profile": "born_digital" if not detected else "scanned" if len(detected) == len(pages) else "mixed",
                "detected_ocr_pages": len(detected), "scheduled_ocr_pages": len(targets), "ocr_strategy": strategy,
                "ocr_decision": decision, "ocr_reason_counts": reasons, "ocr_detection_version": OCR_DETECTION_VERSION}
            item.save(update_fields=["preflight_summary", "updated_at"])
        attempt.output_summary = {"pages": len(pages), "ocr_required": bool(targets), "catalog_metadata_changed": False}
        attempt.save(update_fields=["output_summary", "updated_at"])
    set_stage(item, UploadItem.Status.INDEXING, 82)
    with processing_attempt(item, "index"):
        index_asset(normalized, is_public=False)
    # Supplemental material stays local until a separate, explicit public
    # preparation command. An upload is not permission to transmit to a CDN.
    with transaction.atomic():
        Edition.objects.select_for_update().get(pk=edition.pk)
        set_stage(item, UploadItem.Status.READY, 100)
        if targets and not normalized.is_current and not document_asset_is_published(normalized):
            queue_ocr_job(normalized, upload_item=item, actor=item.batch.created_by)
    return item


def run_pipeline(item_id: str) -> UploadItem:
    item = UploadItem.objects.select_related("batch").get(pk=item_id)
    if item.status in {
        UploadItem.Status.PUBLISHED,
        UploadItem.Status.DELETED,
    } or (
        item.status == UploadItem.Status.READY
        and item.edition_id
        and item.asset_id
    ):
        return item
    cleanup_source = None
    try:
        if staged_file(item):
            if not workspace_file(item).get("generate_reader"):
                transition_upload_item(item, UploadItem.WorkflowState.READY, actor=item.batch.created_by,
                                       reason="保留原件，无阅读副本生成授权", force=True)
                item.status, item.stage_progress = UploadItem.Status.READY, 100
                item.save(update_fields=["status", "stage_progress", "updated_at"])
                return item
            with processing_attempt(item, "reader_conversion", reuse_completed=workspace_file(item).get("converted", False)) as attempt:
                prepare_reader_input(item)
                attempt.output_summary = {"original_asset_id": workspace_file(item).get("original_asset_id"),
                                          "reader_sha256": item.sha256, "staged": True}
                attempt.save(update_fields=["output_summary", "updated_at"])
        block_reason = initial_ingestion_block_reason(item)
        if block_reason:
            if is_r2_pre_import_block(block_reason):
                raise InitialIngestionPrerequisiteNotReady(block_reason)
            raise SourceFileMissing(
                initial_ingestion_block_message(block_reason),
                error_code=block_reason,
            )
        source_path, cleanup_source = materialize_field_file(item.file)
        set_stage(item, UploadItem.Status.VALIDATING, 5)
        with processing_attempt(
            item,
            "validate",
            reuse_completed=bool(
                item.sha256
                and item.byte_size
                and (item.preflight_summary or {}).get("mime_type") == "application/pdf"
            ),
        ) as attempt:
            if attempt.should_run:
                if not is_pdf(source_path):
                    raise ValueError("文件内容不是有效 PDF。")
                validate_pdf_structure(source_path, settings.MAX_PDF_PAGES)
                assembled_digest_available = bool(
                    item.sha256
                    and item.byte_size
                    and source_path.stat().st_size == item.byte_size
                )
                if not assembled_digest_available:
                    item.sha256, item.byte_size = sha256_file(source_path)
                item.save(update_fields=["sha256", "byte_size", "updated_at"])
                duplicate = Asset.objects.filter(
                    sha256=item.sha256,
                    kind=Asset.Kind.ORIGINAL,
                ).exclude(pk=item.asset_id).select_related("edition__work").first()
                item.preflight_summary = {
                    **({"file_workspace": workspace_file(item)} if staged_file(item) else {}),
                    **({"intake_identity": item.preflight_summary["intake_identity"]}
                       if (item.preflight_summary or {}).get("intake_identity") else {}),
                    **({"catalog_reconciliation": item.preflight_summary["catalog_reconciliation"]}
                       if (item.batch.source in {"edition-supplement", "edition-replace"} or (item.preflight_summary or {}).get("intake_identity"))
                       and (item.preflight_summary or {}).get("catalog_reconciliation") else {}),
                    "filename": item.source_filename,
                    "size_bytes": item.byte_size,
                    "sha256": item.sha256,
                    "mime_type": "application/pdf",
                    "exact_duplicate": bool(duplicate),
                    "duplicate_asset_id": str(duplicate.id) if duplicate else "",
                    "duplicate_policy": item.batch.duplicate_policy,
                    "checksum_source": (
                        "streamed_chunk_assembly"
                        if assembled_digest_available
                        else "validated_source_read"
                    ),
                }
                item.save(update_fields=["preflight_summary", "updated_at"])
                if duplicate and not item.asset_id:
                    raise DuplicateDocument(duplicate)

        if (item.preflight_summary or {}).get("intake_identity", {}).get("mode") == "use_edition" and not staged_file(item):
            # Confirmed intake uses the same staged-file lifecycle as the file
            # workspace. Existing reader files and metadata stay authoritative.
            edition = Edition.objects.select_related("work").get(pk=item.edition_id)
            original = _copy_asset(item, edition, Asset.Kind.ORIGINAL, item.source_filename)
            item.asset = original
            item.preflight_summary = {**item.preflight_summary, "file_workspace": {
                "staged": True, "action": "supplement", "generate_reader": True, "extension": "pdf",
                "original_asset_id": str(original.pk), "original_sha256": item.sha256,
                "original_size": item.byte_size, "version": original.version, "converted": True,
                "expected_reader_asset_id": None}}
            item.save(update_fields=["asset", "preflight_summary", "updated_at"])
        if staged_file(item):
            return _run_staged_file_pipeline(item, source_path)

        set_stage(item, UploadItem.Status.METADATA, 18)
        metadata_reusable = bool(
            item.edition_id
            and item.recognized_metadata
            and item.metadata_candidates.exists()
            and not (item.preflight_summary or {}).get("intake_identity", {}).get("setup_pending")
        )
        with processing_attempt(
            item,
            "metadata",
            reuse_completed=metadata_reusable,
        ) as attempt:
            if attempt.should_run:
                candidates, first_text = extract_local_candidates(source_path)
                provider_warnings = ["自动处理仅使用本地资料；外部书目须在工作页明确查找免费来源。"]
                ai_summary = {"status": "disabled"}
                candidates.extend(controlled_vocabulary_candidates(first_text))
                selected = select_best(candidates)
                _persist_candidates(item, candidates, selected)
                item.recognized_metadata = selected
                item.save(update_fields=["recognized_metadata", "updated_at"])
                if item.batch.source == "stl4-upload" and not item.edition_id:
                    # Recognition produces candidates. Only an explicit intake
                    # decision may create/reuse a Work and publication Edition.
                    title = str(selected.get("title") or "").strip()
                    if title:
                        persist_resolution_candidates(item, target_type="work", source_name=title)
                    item.status, item.stage_progress = UploadItem.Status.NEEDS_REVIEW, 25
                    item.save(update_fields=["status", "stage_progress", "updated_at"])
                    transition_upload_item(item, UploadItem.WorkflowState.NEEDS_REVIEW,
                        actor=item.batch.created_by, reason="等待确认作品、出版版本与文件归属", force=True)
                    attempt.output_summary = {"candidate_count": len(candidates), "awaiting_intake_confirmation": True}
                    attempt.save(update_fields=["output_summary", "updated_at"])
                    return item
                edition = _create_or_update_catalog(item, selected, candidates, first_text)
                if (item.preflight_summary or {}).get("intake_identity", {}).get("setup_pending"):
                    item.preflight_summary["intake_identity"]["setup_pending"] = False
                    item.save(update_fields=["preflight_summary", "updated_at"])
                attempt.output_summary = {
                    "candidate_count": len(candidates),
                    "provider_warnings": provider_warnings,
                    "ai_metadata": ai_summary,
                }
                attempt.save(update_fields=["output_summary", "updated_at"])
            else:
                candidates = _reload_candidates(item)
                _, first_text = extract_local_candidates(source_path)
                selected = dict(item.recognized_metadata or {})
                edition = Edition.objects.select_related("work").get(pk=item.edition_id)
                provider_warnings = ["已复用完成的元数据阶段。"]
                ai_summary = {"status": "reused"}

        set_stage(item, UploadItem.Status.EXTRACTING, 32)
        asset_reusable = bool(
            item.asset_id
            and edition.assets.filter(
                kind=Asset.Kind.NORMALIZED,
                sha256=item.sha256,
                text_revision=0,
            ).exists()
        )
        with processing_attempt(
            item,
            "asset",
            reuse_completed=asset_reusable,
        ) as attempt:
            if attempt.should_run:
                original = _copy_asset(item, edition, Asset.Kind.ORIGINAL, item.source_filename)
                item.asset = original
                item.save(update_fields=["asset", "updated_at"])
                normalized = _copy_asset(
                    item,
                    edition,
                    Asset.Kind.NORMALIZED,
                    edition.canonical_filename,
                )
                if normalized.source_asset_id != original.id:
                    normalized.source_asset = original
                    normalized.save(update_fields=["source_asset", "updated_at"])
                if not staged_file(item):
                    edition.public_asset_prepared_at = timezone.now()
                    edition.save(update_fields=["public_asset_prepared_at", "updated_at"])
            else:
                original = Asset.objects.get(pk=item.asset_id)
                normalized = edition.assets.get(
                    kind=Asset.Kind.NORMALIZED,
                    sha256=item.sha256,
                    text_revision=0,
                )

        prepare_early_cover_candidates(item, normalized)
        if ai_summary.get("status") == "deferred_for_cover":
            with processing_attempt(item, "metadata_ai", reuse_completed=False) as attempt:
                ai_candidates, ai_summary = metadata_candidates_from_ai(first_text, upload_item=item)
                candidates.extend(ai_candidates)
                selected = select_best(candidates)
                _persist_candidates(item, candidates, selected)
                item.recognized_metadata = selected
                item.save(update_fields=["recognized_metadata", "updated_at"])
                edition = _create_or_update_catalog(item, selected, candidates, first_text)
                attempt.output_summary = ai_summary
                attempt.save(update_fields=["output_summary", "updated_at"])

        with processing_attempt(item, "text_extraction", reuse_completed=False) as attempt:
            from catalog.services.document_intelligence import stage_document_asset

            normalized = stage_document_asset(
                normalized, stage_key=f"upload-native:{item.pk}:{attempt.pk}",
            )
            pages, detected_needs_ocr = extract_native_pages(normalized.file.path)
            detected_page_indexes = ocr_required_page_indexes(pages)
            if item.batch.ocr_strategy == UploadBatch.OcrStrategy.FORCE:
                ocr_page_indexes = [page.index for page in pages]
            elif item.batch.ocr_strategy == UploadBatch.OcrStrategy.SKIP:
                ocr_page_indexes = []
            else:
                ocr_page_indexes = detected_page_indexes
            needs_ocr = bool(ocr_page_indexes)
            text_profile = (
                "born_digital"
                if not detected_page_indexes
                else "scanned"
                if len(detected_page_indexes) == len(pages)
                else "mixed"
            )
            item.preflight_summary = {
                **(item.preflight_summary or {}),
                "page_count": len(pages),
                "text_profile": text_profile,
                "detected_ocr_pages": len(detected_page_indexes),
                "scheduled_ocr_pages": len(ocr_page_indexes),
                "ocr_strategy": item.batch.ocr_strategy,
                "language": selected.get("language", ""),
            }
            ocr_reason_counts: dict[str, int] = {}
            for page in pages:
                for reason in page.ocr_reasons:
                    ocr_reason_counts[reason] = ocr_reason_counts.get(reason, 0) + 1
            if item.batch.ocr_strategy == UploadBatch.OcrStrategy.FORCE:
                ocr_decision = "forced"
            elif item.batch.ocr_strategy == UploadBatch.OcrStrategy.SKIP and detected_needs_ocr:
                ocr_decision = "skipped"
            elif needs_ocr:
                ocr_decision = "required"
            else:
                ocr_decision = "not_required"
            item.preflight_summary.update(
                {
                    "ocr_reason_counts": ocr_reason_counts,
                    "ocr_decision": ocr_decision,
                    "ocr_detection_version": OCR_DETECTION_VERSION,
                }
            )
            item.save(update_fields=["preflight_summary", "updated_at"])
            if needs_ocr:
                method = "pending_ocr"
            elif (
                item.batch.ocr_strategy == UploadBatch.OcrStrategy.SKIP
                and detected_needs_ocr
            ):
                method = "ocr_disabled"
            else:
                method = "embedded"
            persist_pages(normalized, pages)
            normalized.page_count = len(pages)
            normalized.extraction_method = method
            normalized.status = Asset.Status.READY
            normalized.validation_status = Asset.ValidationStatus.VALID
            normalized.validation_details = {
                **dict(normalized.validation_details or {}),
                "page_count": len(pages),
                "sha256": normalized.sha256,
                "validated_at": timezone.now().isoformat(),
                "ocr_required_page_indexes": ocr_page_indexes,
                "ocr_reason_counts": ocr_reason_counts,
                "ocr_detection_version": OCR_DETECTION_VERSION,
                "ocr_auto_excluded_page_indexes": auto_excluded_indexes(pages),
                "ocr_strategy": item.batch.ocr_strategy,
                "ocr_detected_page_indexes": detected_page_indexes,
            }
            normalized.save(
                update_fields=[
                    "page_count",
                    "extraction_method",
                    "status",
                    "validation_status",
                    "validation_details",
                    "updated_at",
                ]
            )
            original.page_count = len(pages) if not staged_file(item) or workspace_file(item).get("extension") == "pdf" else 0
            original.status = Asset.Status.READY
            original.validation_status = Asset.ValidationStatus.VALID
            original.validation_details = {
                "page_count": len(pages),
                "sha256": original.sha256,
                "validated_at": timezone.now().isoformat(),
            }
            original.save(
                update_fields=[
                    "page_count",
                    "status",
                    "validation_status",
                    "validation_details",
                    "updated_at",
                ]
            )
            if needs_ocr:
                edition.ocr_status = OcrStatus.PENDING
            elif (
                item.batch.ocr_strategy == UploadBatch.OcrStrategy.SKIP
                and detected_needs_ocr
            ):
                edition.ocr_status = OcrStatus.DISABLED
            else:
                edition.ocr_status = OcrStatus.NOT_REQUIRED
            edition.page_label_status = (
                PageLabelStatus.READY
                if pages and all(page.label_source == Page.LabelSource.PDF_PAGE_LABELS for page in pages)
                else PageLabelStatus.NEEDS_REVIEW
            )
            edition.semantic_index_status = (
                SemanticIndexStatus.NOT_INDEXED
                if edition.ocr_status == OcrStatus.DISABLED
                else SemanticIndexStatus.PENDING
            )
            if not staged_file(item):
                edition.save(
                    update_fields=[
                        "ocr_status",
                        "page_label_status",
                        "semantic_index_status",
                        "updated_at",
                    ]
                )
            document_intelligence = best_effort_native_extraction(
                normalized,
                actor=item.batch.created_by,
                schedule_claims=not staged_file(item),
            )
            front_matter_intelligence = run_front_matter_intelligence(
                normalized,
                upload_item=item,
                actor=item.batch.created_by,
                schedule_ocr=False,
            )
            ocr_skipped = item.batch.ocr_strategy == UploadBatch.OcrStrategy.SKIP
            ocr_page_indexes = (
                []
                if ocr_skipped
                else sorted(
                    {
                        int(index)
                        for index in (normalized.validation_details or {}).get(
                            "ocr_required_page_indexes", []
                        )
                        if str(index).isdigit() and int(index) > 0
                    }
                )
            )
            needs_ocr = bool(ocr_page_indexes) and not ocr_skipped
            if needs_ocr and edition.ocr_status != OcrStatus.PENDING:
                edition.ocr_status = OcrStatus.PENDING
                edition.save(update_fields=["ocr_status", "updated_at"])
            attempt.output_summary = {
                "pages": len(pages),
                "method": method,
                "ocr_required": needs_ocr,
                "ocr_target_pages": len(ocr_page_indexes),
                "ocr_reason_counts": ocr_reason_counts,
                "ocr_strategy": item.batch.ocr_strategy,
                "ocr_detected": detected_needs_ocr,
                "document_intelligence": document_intelligence,
                "front_matter_intelligence": front_matter_intelligence,
            }
            attempt.save(update_fields=["output_summary", "updated_at"])

        canonical_first_text = "\n".join(page.text for page in pages[:5])
        candidates = _reload_candidates(item)
        selected = select_best(candidates)
        item.recognized_metadata = selected
        item.save(update_fields=["recognized_metadata", "updated_at"])
        edition = _create_or_update_catalog(
            item,
            selected,
            candidates,
            canonical_first_text,
        )
        classification_chunks = []
        classification_chars = 0
        for page in pages:
            if not page.text.strip() or classification_chars >= 250_000:
                continue
            remaining = 250_000 - classification_chars
            chunk = f"PDF 第 {page.index} 页\n{page.text[:remaining]}"
            classification_chunks.append(chunk)
            classification_chars += len(chunk)
        classification_text = "\n".join(classification_chunks)
        candidates = [
            candidate
            for candidate in candidates
            if candidate.source != "controlled_vocabulary_match_v1"
        ]
        candidates.extend(controlled_vocabulary_candidates(classification_text))
        selected = select_best(candidates)
        _persist_candidates(item, candidates, selected)
        item.recognized_metadata = selected
        item.save(update_fields=["recognized_metadata", "updated_at"])
        if canonical_first_text.strip() and (
            method != "embedded"
            or len(canonical_first_text) > len(first_text) * 1.2
        ):
            with processing_attempt(item, "metadata_refinement", reuse_completed=False) as attempt:
                refined = extract_text_candidates(
                    canonical_first_text,
                    source="ocr_first_pages" if method.startswith(("rapidocr", "paddleocr", "remote_ocr")) else "canonical_first_pages",
                )
                candidates = [*candidates, *refined]
                provider_warnings = ["自动处理仅使用本地资料；外部书目须在工作页明确查找免费来源。"]
                candidates = [
                    candidate
                    for candidate in candidates
                    if candidate.source != "controlled_vocabulary_match_v1"
                ]
                candidates.extend(controlled_vocabulary_candidates(classification_text))
                selected = select_best(candidates)
                _persist_candidates(item, candidates, selected)
                item.recognized_metadata = selected
                item.save(update_fields=["recognized_metadata", "updated_at"])
                edition = _create_or_update_catalog(
                    item,
                    selected,
                    candidates,
                    canonical_first_text,
                )
                rename_normalized_asset(normalized, edition.canonical_filename)
                attempt.output_summary = {
                    "source": method,
                    "candidate_count": len(candidates),
                    "selected_fields": sorted(selected),
                    "provider_warnings": provider_warnings,
                    "ai_metadata": ai_summary,
                }
                attempt.save(update_fields=["output_summary", "updated_at"])

        with processing_attempt(item, "publication_place_detection", reuse_completed=False) as attempt:
            place_evidence = detect_publication_places(
                normalized,
                force=True,
                allow_targeted_ocr=(
                    not needs_ocr
                    and item.batch.ocr_strategy != UploadBatch.OcrStrategy.SKIP
                ),
            )
            attempt.output_summary = {
                "candidate_count": len(place_evidence),
                "targeted_ocr_deferred": needs_ocr,
                "confirmed": sum(
                    1
                    for evidence in place_evidence
                    if evidence.verification_status in {"auto_confirmed", "manually_confirmed", "manually_corrected"}
                ),
            }
            attempt.save(update_fields=["output_summary", "updated_at"])

        if edition.work.document_type not in {"book", "journal_issue"} and not staged_file(item):
            with processing_attempt(item, "recommendation_image", reuse_completed=False) as attempt:
                image = generate_recommendation_image(normalized)
                attempt.output_summary = {
                    "generated": bool(image),
                    "document_type": edition.work.document_type,
                }
                attempt.save(update_fields=["output_summary", "updated_at"])

        # Theory suggestions depend on the persisted PDF text and page mapping.
        # Failure here must not make the document unreadable or unpublishable.
        try:
            with processing_attempt(item, "theory_suggestions", reuse_completed=False) as attempt:
                result = generate_theory_review_tasks(
                    normalized,
                    actor=item.batch.created_by,
                    force=False,
                )
                attempt.output_summary = result
                attempt.save(update_fields=["output_summary", "updated_at"])
        except Exception as exc:
            AuditEvent.objects.create(
                actor=item.batch.created_by,
                action="theory_suggestions_failed",
                object_type="Asset",
                object_id=str(normalized.id),
                after={"error": str(exc)[:1000]},
            )

        set_stage(item, UploadItem.Status.INDEXING, 78)
        with processing_attempt(item, "search_index", reuse_completed=False) as attempt:
            result = index_asset(normalized, is_public=False)
            attempt.output_summary = result
            attempt.save(update_fields=["output_summary", "updated_at"])
            if result.get("status") != "staging_only" and result.get("documents", 0):
                edition.search_indexed_at = timezone.now()
                edition.save(update_fields=["search_indexed_at", "updated_at"])

        set_stage(item, UploadItem.Status.READY, 88)
        if not _ensure_cloud_copy(item, normalized):
            return UploadItem.objects.get(pk=item.pk)

        if needs_ocr and item.batch.ocr_strategy != UploadBatch.OcrStrategy.SKIP:
            queue_ocr_job(
                normalized,
                upload_item=item,
                actor=item.batch.created_by,
            )
        else:
            # Replacement activation queues its forced semantic rebuild after
            # the new asset becomes current. Do not create a second job before
            # activation, because a failed first attempt could invalidate the
            # only active index target and make publication fail spuriously.
            if (
                not item.replacement_of_asset_id
                and not staged_file(item)
                and edition.ocr_status != OcrStatus.DISABLED
            ):
                queue_semantic_job(normalized, force=False, actor=item.batch.created_by)
            if not staged_file(item):
                queue_page_label_job(
                    normalized,
                    upload_item=item,
                    actor=item.batch.created_by,
                )
            # External bibliography is an explicit free-source action. Old
            # batch flags do not authorize an automatic network request.
        if item.replacement_of_asset_id:
            with processing_attempt(item, "replacement_activation", reuse_completed=False) as attempt:
                result = _finalize_item_publication(item, normalized)
                attempt.output_summary = result
                attempt.save(update_fields=["output_summary", "updated_at"])
        else:
            item.status = UploadItem.Status.READY
            item.stage_progress = 100
            item.save(update_fields=["status", "stage_progress", "updated_at"])
        return item
    except ProcessingCancelled:
        return UploadItem.objects.get(pk=item.pk)
    except DuplicateDocument as exc:
        edition_bound_file = item.batch.source in {"edition-supplement", "edition-replace"}
        if not edition_bound_file:
            item.asset = exc.asset
            item.edition = exc.asset.edition
        policy = item.batch.duplicate_policy
        if edition_bound_file:
            item.status = UploadItem.Status.NEEDS_REVIEW
            item.error_code = "duplicate_edition_file"
            item.error_message = "发现与已有馆藏相同的 PDF，请核对重复判断。当前作品和出版版本保持不变，未自动关联另一版本。"
            target_workflow = UploadItem.WorkflowState.NEEDS_REVIEW
        elif policy == UploadBatch.DuplicatePolicy.BLOCK_EXACT:
            item.status = UploadItem.Status.FAILED
            item.error_code = "duplicate_document_blocked"
            item.error_message = f"{exc}。该批次设置为阻止完全重复文件。"
            target_workflow = UploadItem.WorkflowState.FAILED
        elif policy == UploadBatch.DuplicatePolicy.ALLOW:
            item.status = UploadItem.Status.READY
            item.stage_progress = 100
            item.error_code = ""
            item.error_message = ""
            item.preflight_summary = {
                "duplicate": True,
                "policy": policy,
                "linked_asset_id": str(exc.asset.id),
                "detail": "完全相同的 PDF 已关联到现有馆藏，没有复制第二份原文件。",
            }
            target_workflow = UploadItem.WorkflowState.READY
        else:
            item.status = UploadItem.Status.NEEDS_REVIEW
            item.error_code = "duplicate_document"
            item.error_message = str(exc)
            target_workflow = UploadItem.WorkflowState.NEEDS_REVIEW
        item.save(
            update_fields=[
                "asset",
                "edition",
                "status",
                "stage_progress",
                "preflight_summary",
                "error_code",
                "error_message",
                "updated_at",
            ]
        )
        transition_upload_item(
            item,
            target_workflow,
            actor=item.batch.created_by,
            reason=f"发现完全重复 PDF，批次策略为 {policy}",
            force=True,
        )
        return item
    except PublicationBlocked as exc:
        item.status = UploadItem.Status.NEEDS_REVIEW
        item.error_code = exc.__class__.__name__
        item.error_message = str(exc)
        item.save(update_fields=["status", "error_code", "error_message", "updated_at"])
        transition_upload_item(
            item,
            UploadItem.WorkflowState.NEEDS_REVIEW,
            actor=item.batch.created_by,
            reason="处理结果需要人工复核",
            force=True,
        )
        return item
    except (InitialIngestionPrerequisiteNotReady, UploadExecutionLost):
        raise
    except Exception as exc:
        item.status = UploadItem.Status.FAILED
        item.error_code = str(getattr(exc, "error_code", "") or exc.__class__.__name__)
        item.error_message = str(exc)[:4000]
        item.retry_count += 1
        item.save(
            update_fields=[
                "status",
                "error_code",
                "error_message",
                "retry_count",
                "updated_at",
            ]
        )
        transition_upload_item(
            item,
            UploadItem.WorkflowState.FAILED,
            actor=item.batch.created_by,
            reason=f"处理失败：{item.error_code}",
            force=True,
        )
        raise
    finally:
        if cleanup_source:
            cleanup_source()
        refresh_batch(item.batch)


def resume_publication_for_asset(asset_id: str) -> None:
    asset = Asset.objects.select_related("edition").filter(
        pk=asset_id,
        kind=Asset.Kind.NORMALIZED,
    ).first()
    if asset is None:
        return
    item = UploadItem.objects.filter(
        edition_id=asset.edition_id,
        asset__version=asset.version,
        status=UploadItem.Status.SYNCING_CLOUD,
    ).select_related(
        "edition__work",
        "batch",
        "replacement_of_asset",
    ).first()
    if item is None:
        return
    try:
        if asset.status != Asset.Status.READY:
            raise PublicationBlocked(["规范阅读文件未就绪"])
        if item.replacement_of_asset_id:
            _finalize_item_publication(item, asset)
        else:
            item.status = UploadItem.Status.READY
            item.stage_progress = 100
            item.error_code = ""
            item.error_message = ""
            item.save(
                update_fields=[
                    "status",
                    "stage_progress",
                    "error_code",
                    "error_message",
                    "updated_at",
                ]
            )
            if staged_file(item):
                return
            if item.edition.ocr_status == OcrStatus.PENDING:
                queue_ocr_job(asset, upload_item=item, actor=item.batch.created_by)
            elif item.edition.ocr_status in {OcrStatus.NOT_REQUIRED, OcrStatus.SUCCEEDED}:
                queue_semantic_job(asset, force=False, actor=item.batch.created_by)
    except PublicationBlocked as exc:
        item.status = UploadItem.Status.NEEDS_REVIEW
        item.error_code = "PublicationBlocked"
        item.error_message = str(exc)
        item.save(update_fields=["status", "error_code", "error_message", "updated_at"])
    finally:
        refresh_batch(item.batch)

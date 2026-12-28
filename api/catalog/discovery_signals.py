"""Record compilation refreshes in the publication transaction. Dispatch only after commit."""
import logging

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.db.models.signals import post_delete, post_save
from catalog import models

logger = logging.getLogger(__name__)

_EVENT_BOOKKEEPING = frozenset({
    "status", "attempts", "next_attempt_at", "lease_token", "lease_expires_at",
    "last_error_code", "last_error_message", "processed_at", "updated_at",
})


def _wake():
    try:
        if cache.add("discovery:reconcile:dispatch", True, timeout=30):
            from catalog.discovery_index_tasks import reconcile_discovery_index
            reconcile_discovery_index.apply_async(countdown=3,
                queue=getattr(settings, "DISCOVERY_INDEX_TASK_QUEUE", "discovery_index"), expires=240)
    except Exception as exc:
        # Publication remains durable if the derived queue is down. Periodic
        # reconciliation and Processing Center recover/report the missing work.
        logger.warning("Discovery update dispatch unavailable: %s", type(exc).__name__)


def _mark_compilation(sender, instance, raw=False, update_fields=None, using=None, **kwargs):
    """Keep the subscription recoverable if the publisher exits before on_commit."""
    if (raw or not getattr(settings, "MAC_INTELLIGENCE_ENABLED", False)
            or (update_fields is not None and "status" not in update_fields)
            or instance.status != sender.Status.COMPLETED or not instance.catalog_revision_id
            or instance.event_type not in (sender.EventType.CATALOG_PUBLISHED, sender.EventType.CATALOG_UPDATED)):
        return
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.semantic_search import viewer_access_statuses

    # No enrollment, parsing or task dispatch here. Use the same current-file
    # predicates as retrieval and leave explicit pauses and existing work alone.
    active = source_queryset("edition", viewer_access_statuses(authenticated=True)).using(using).filter(
        active_catalog_revision_id=instance.catalog_revision_id,
        active_catalog_revision__knowledge_events__pk=instance.pk,
        active_catalog_revision__knowledge_events__status=sender.Status.COMPLETED,
        active_catalog_revision__knowledge_events__event_type=instance.event_type,
    )
    eligible = models.KnowledgeCompilation.objects.using(using).filter(
        enabled=True, pending_refresh=False, edition_id__in=active.order_by().values("pk"),
        latest_run__edition_id=F("edition_id"), latest_run__status__in=("succeeded", "partial", "empty"),
    ).exclude(latest_run__document_revision_id=F("edition__active_catalog_revision__document_revision_id"))
    eligible.update(pending_refresh=True, next_refresh_at=None, refresh_failures=0)


post_save.connect(_mark_compilation, sender=models.KnowledgePublicationEvent, weak=False,
                  dispatch_uid="compilation:publication:pending")


def _changed(sender, instance, **kwargs):
    if not getattr(settings, "DISCOVERY_ENABLED", False) or kwargs.get("raw"):
        return
    fields = kwargs.get("update_fields")
    if (sender is models.KnowledgePublicationEvent and fields
            and fields <= _EVENT_BOOKKEEPING and instance.status != "completed"):
        # Claiming a lease or rescheduling a wait changes no source. Actual
        # activation and withdrawal still signal via the revision and edition.
        return
    transaction.on_commit(_wake)


for _model in (
    models.Edition, models.Asset, models.Page, models.DocumentRevision,
    models.EvidenceSpan, models.CatalogPublicationRevision, models.KnowledgePublicationEvent,
    models.Person, models.ScholarProfile, models.KnowledgeNode, models.KnowledgeNodeAlias,
    models.Topic, models.Discipline, models.Subdiscipline, models.Concept,
    models.ReadingPath, models.ReadingPathItem, models.ReadingPathStage,
    models.RecommendationIssue, models.EditorialRevision, models.EvidenceCuration,
    models.TheoryTimelineEvent, models.WorkKnowledgeRelation,
):
    post_save.connect(_changed, sender=_model, weak=False, dispatch_uid=f"discovery:{_model.__name__}:save")
    post_delete.connect(_changed, sender=_model, weak=False, dispatch_uid=f"discovery:{_model.__name__}:delete")

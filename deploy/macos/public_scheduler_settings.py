"""Mac public origin. Resume publication and search without replaying old intake."""
from config.settings import *  # noqa: F403

PUBLIC_PERIODIC_TASKS = {
    "catalog.intelligent_queue.tick",
    "distribution.tasks.rotate_private_copies",
    "distribution.tasks.recover_continuity",
    "ingestion.tasks.record_ingestion_worker_heartbeat",
    "catalog.tasks.aggregate_anonymous_searches",
    "catalog.tasks.heartbeat_claim_executor",
    "catalog.tasks.recover_knowledge_publication_events",
    "catalog.tasks.recover_projection_queue",
    "catalog.tasks.reconcile_discovery_index",
    "catalog.tasks.recover_semantic_index_queue",
    "catalog.tasks.recover_query_lexicon_events",
}

CELERY_BEAT_SCHEDULE = {
    name: entry for name, entry in CELERY_BEAT_SCHEDULE.items()
    if entry["task"] in PUBLIC_PERIODIC_TASKS
}

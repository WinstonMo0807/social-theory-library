"""Opt-in source check within an existing curation lease. Never a second model job."""
from time import monotonic

from django.db import transaction

from catalog.models import KnowledgeCompilation
from ..intelligence import _guard, _save_artifact, identity
from ..knowledge_sources import digest
from ..academic_reading import ensure
from .compilation_intake import subscription_plan


def record(run, config, lease):
    """Fail closed on changed admission. Do not hold SQL locks while reading a book."""
    # A subscription with an empty profile follows the site default. A model
    # selected through that fallback must not opt the subscription into this pilot.
    if not KnowledgeCompilation.objects.filter(pk=run.scope["compilation_id"], latest_run=run,
                                              profile_key=run.profile_key).exists():
        return None
    ensure(lease and config.enabled and config.profile_key == run.profile_key and
           run.model_identity == identity(config), "ordered_profile_changed")
    started = monotonic()
    next_check = started

    def check():
        nonlocal next_check
        if monotonic() >= next_check:
            _guard(run, lease)
            next_check = monotonic() + 1

    receipt = subscription_plan(run.pk, run.version, check)
    manifest = dict(protocol="ordered-intake-1", source=run.input_hash, version=run.version)
    unit = f"ordered-intake:{run.version}"
    with transaction.atomic():
        sub = KnowledgeCompilation.objects.select_for_update().filter(
            pk=run.scope["compilation_id"], latest_run=run, enabled=True, pending_refresh=False,
            profile_key=run.profile_key, requested_hash=receipt["request"]).first()
        ensure(sub is not None, "inactive_subscription")
        current = _guard(run, lease, lock=True)
        ensure(current.stage == 1 and current.status == "running" and current.input_hash == run.input_hash
               and current.model_identity == run.model_identity and receipt["model"] == digest(run.model_identity),
               "changed_run")
        previous = current.artifacts.filter(stage=1, unit=unit).first()
        if previous:
            ensure(previous.input_manifest == manifest and previous.output == receipt and
                   previous.output_hash == digest(receipt) and previous.status == "succeeded",
                   "changed_planning_receipt")
            return previous
        return _save_artifact(current, 1, unit, manifest, receipt, lease=lease,
                              elapsed=round((monotonic()-started)*1000))

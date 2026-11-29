"""Inspect or explicitly resume the original candidate run; preserve every receipt."""
import json
import argparse
import os
from pathlib import Path
import sys
from copy import deepcopy

from candidate_endpoint import configuration
from candidate_run_state import inspect_state, write_receipt, REQUEST_ID


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume", action="store_true", help="Resume only this original persisted run after resource recovery")
    parser.add_argument("--expected-version", type=int, help="Required for resume; rejects a repeated or stale invocation")
    parser.add_argument("--expected-output-tokens", type=int, choices=(1024, 4096), default=1024)
    parser.add_argument("--set-output-tokens", type=int, choices=(4096,), help="Explicit isolated profile transition, preserving this run")
    parser.add_argument("--transition-reason", help="Required audit explanation for an authorized profile transition")
    args = parser.parse_args()
    if args.resume and args.expected_version is None:
        parser.error("--resume requires --expected-version; inspect first and preserve the original run")
    if args.set_output_tokens and (not args.resume or not args.transition_reason or args.expected_output_tokens != 1024):
        parser.error("Budget transition requires resume, explicit reason, and the original 1024-token profile")
    root = Path(__file__).resolve().parents[2]
    lab = Path.home() / ".local/share/stl/mac-intelligence-20261117/lab"
    config = configuration(lab / "mcp-config.json")
    if os.environ.get("STL_CANDIDATE") != "mac-intelligence-20261117":
        raise ValueError("Explicit candidate environment required")
    os.environ["AI_ENDPOINT_STL_CANDIDATE"] = config["model_api_url"].removesuffix("/v1")
    os.environ["AI_CREDENTIAL_STL_CANDIDATE"] = os.environ["STL_CANDIDATE_MODEL_TOKEN"]
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    sys.path.insert(0, str(root / "api"))
    import django
    django.setup()
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from common.ai_runtime import validate_runtime_profile
    from catalog.services.intelligence import control_run
    from catalog.services.intelligence_evaluation import inspect_run
    if str(settings.DATABASES["default"]["NAME"]) != "stl_candidate" or not settings.CELERY_TASK_ALWAYS_EAGER:
        raise ValueError("Requires candidate DB and its explicit eager task execution")
    actor = get_user_model().objects.get(pk=config["actor_id"])
    run, state = inspect_state(config)
    key = "stl-candidate-social-20261117"
    profile = {"key": key, "capability": "curation_reasoning", "provider": "openai_compatible",
        "model": config["model"], "enabled": True, "temperature": 0,
        "max_output_tokens": args.expected_output_tokens, "timeout_seconds": 120, "max_input_chars": 24000,
        "endpoint_alias": "stl-candidate", "credential_alias": "stl-candidate",
        "retrieval_profile": "stable", "answer_behavior": "candidate_judge_only", "fallback_profile_key": "",
        "reasoning": {"json_mode": "json_object", "evidence_mode": "source_span_ids_v2",
                      "social_semantics": "stl.social-semantics.v1", "model_artifact": config["model_artifact"]}}
    if state["profile"] != validate_runtime_profile(profile).safe_dict():
        raise ValueError("Existing candidate profile differs; preserve the original")
    if args.resume and run.version != args.expected_version:
        raise ValueError("Original run version changed; do not resume again")
    before = write_receipt(lab, f"curation-v{run.version}-before", state)
    transition = None
    if args.set_output_tokens:
        from django.db import transaction
        from catalog import models as m
        from common.ai_runtime import current_profile_document
        from catalog.services.query_lexicon.mutations import acquire_entity_lock
        from catalog.services.knowledge_compilation import run_configuration
        from catalog.services.intelligence_provider import identity
        from reading.runtime_profiles import save_runtime_profile_document
        from ingestion.models import AuditEvent
        if run.status != "failed" or run.error.get("code") != "ai_invalid_output":
            raise ValueError("Budget transition requires the original observed invalid-output failure")
        updated = deepcopy(state["profile_document"])
        next(row for row in updated["profiles"] if row["key"] == key)["max_output_tokens"] = args.set_output_tokens
        audit_request = f"{REQUEST_ID}:output-budget:{args.expected_output_tokens}:{args.set_output_tokens}:v{run.version}"
        with transaction.atomic():
            acquire_entity_lock('provider_configuration', 'research_source_registry')
            locked = m.CurationRun.objects.select_for_update().get(pk=run.pk)
            if locked.version != args.expected_version or locked.status != "failed" or current_profile_document() != state["profile_document"]:
                raise ValueError("Run or profile changed before transition; preserved snapshot, no overwrite")
            save_runtime_profile_document(updated, actor=actor, request_id=audit_request)
        after_run, after_state = inspect_state(config)
        planned_identity = identity(run_configuration(after_run))
        if planned_identity["max_output_tokens"] != args.set_output_tokens:
            raise ValueError("Runtime did not adopt the explicit output budget; do not resume")
        transition = write_receipt(lab, f"curation-v{run.version}-profile-transition", {
            "kind": "explicit_candidate_profile_transition", "reason": args.transition_reason,
            "run_id": str(run.pk), "request_id": REQUEST_ID, "before_snapshot": before,
            "after_state": after_state, "next_execution_identity": planned_identity,
            "audit_events": list(AuditEvent.objects.filter(request_id=audit_request).values()),
            "cache_contract": "intelligence_provider.identity includes max_output_tokens; _model_artifact hashes identity; only validated matching outputs are reusable"})
    print(json.dumps({"phase": "resume" if args.resume else "inspection_only", "request_id": REQUEST_ID,
                      "snapshot": before, "profile": key, "profile_transition": transition,
                      "page": 50, "model_artifact": config["model_artifact"]}), flush=True)
    if args.resume and run.status in {"waiting_resource", "waiting_executor", "failed"}:
        run = control_run(run.pk, actor, "resume")
        run.refresh_from_db()
    report = inspect_run(run.pk, actor)
    report.update(kind="direct_candidate_curation_not_hermes", error=run.error,
        request_id=REQUEST_ID, version=run.version, scope=run.scope, model_identity=run.model_identity,
        before_snapshot=before, profile_transition=transition, resume_requested=args.resume,
        all_artifacts=list(run.artifacts.order_by("stage", "unit").values("id", "stage", "unit", "status", "usage", "error")))
    saved = write_receipt(lab, f"curation-v{run.version}-result", report)
    print(json.dumps({"run_id": str(run.pk), "status": run.status, "error": run.error,
                      "social_stage_present": report["social_stage_present"], "quality_accepted": False, "receipt": saved}, ensure_ascii=False))


if __name__ == "__main__":
    main()

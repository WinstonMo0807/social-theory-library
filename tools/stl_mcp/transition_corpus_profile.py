"""Explicit, audited output-budget transition; never dispatch or resume a run."""
import argparse
from copy import deepcopy
import json
import re
from uuid import UUID, uuid5

from candidate_run_state import PROFILE_KEY, write_receipt
from run_candidate_corpus import LAB, fingerprint, read_ref, require_unchanged, setup


def proposed_document(document, *, output_tokens, timeout_seconds, compact_json, expected_artifact=None,
        expected_model=None, json_mode=None):
    from common.ai_runtime import validate_profile_document
    if type(output_tokens) is not int or not 4096 < output_tokens <= 8192:
        raise ValueError('Explicit output ceiling must be above 4096 and at most 8192')
    if type(timeout_seconds) is not int or not 120 < timeout_seconds <= 600 or type(compact_json) is not bool:
        raise ValueError('Explicit bounded timeout and boolean compact_json required')
    result = deepcopy(document)
    matches = [row for row in result['profiles'] if row['key'] == PROFILE_KEY]
    if len(matches) != 1:
        raise ValueError('Existing candidate profile must be unique')
    row = matches[0]
    if row['capability'] != 'curation_reasoning' or row['max_input_chars'] != 24000:
        raise ValueError('This transition preserves the original whole-book input budget')
    if row['reasoning'].get('stage2_max_input_chars') is not None:
        raise ValueError('Do not combine the output diagnosis with a changed window granularity')
    row.update(max_output_tokens=output_tokens, timeout_seconds=timeout_seconds)
    row['reasoning']['compact_json'] = compact_json
    if expected_artifact is not None:
        if not isinstance(expected_artifact, str) or not re.fullmatch(r'stl-native-[0-9a-f]{64}', expected_artifact):
            raise ValueError('An exact trusted native artifact ID is required')
        row['reasoning'].update(model_artifact=expected_artifact, expected_artifact=expected_artifact)
    if expected_model is not None:
        # The audited profile must send the same model name that owns the new
        # artifact. Changing only its provenance would retain the old wire model.
        if (expected_artifact is None or not isinstance(expected_model, str)
                or expected_model not in {'Qwen3.5-4B-4bit', 'Qwen3.5-9B-4bit'}):
            raise ValueError('An explicit supported native model and matching artifact are required')
        row['model'] = expected_model
    if json_mode is not None:
        if json_mode not in {'json_schema', 'json_object'}:
            raise ValueError('Unsupported structured output transport mode')
        row['reasoning']['json_mode'] = json_mode
    validate_profile_document(result)
    return result


def transition(saved, checkpoint_ref, *, actor, model, profile, output_tokens, timeout_seconds, compact_json, reason,
        expected_artifact=None, expected_model=None, json_mode=None):
    from django.db import transaction
    from catalog import models as m
    from catalog.services.query_lexicon.mutations import acquire_entity_lock
    from common.ai_runtime import current_profile_document
    from reading.runtime_profiles import save_runtime_profile_document
    from ingestion.models import AuditEvent
    if (not reason or saved.get('kind') != 'corpus57_curation_checkpoint'
            or saved.get('actor_id') != str(actor.pk) or len(saved.get('entries', [])) != 1):
        raise ValueError('A single original failed-book checkpoint and audit reason are required')
    require_unchanged(saved['model_identity'], model)
    require_unchanged(saved['profile_document'], profile)
    expected = saved['entries'][0]
    record = expected['run_record']
    if (not record or record['status'] != 'failed' or record['profile_key'] != PROFILE_KEY
            or record['error'].get('code') != 'ai_invalid_output' or record['scope'] != {'mode': 'whole'}
            or str(record['request_id']) != expected['request_id']
            or not any(a['stage'] == 2 and a['status'] == 'failed'
                and '长度上限' in a['error'].get('message', '') for a in expected['artifacts'])):
        raise ValueError('Original whole-book length failure required; no new or successful run may be replaced')
    updated = proposed_document(profile, output_tokens=output_tokens,
        timeout_seconds=timeout_seconds, compact_json=compact_json,
        expected_artifact=expected_artifact, expected_model=expected_model, json_mode=json_mode)
    before = write_receipt(LAB, 'corpus-output-transition-before', {'checkpoint': checkpoint_ref,
        'state': expected, 'profile_document': profile, 'reason': reason, 'proposed_profile_document': updated})
    audit_request = str(uuid5(UUID(str(record['request_id'])), 'output-budget:' + fingerprint(updated) + ':v' + str(record['version'])))
    with transaction.atomic():
        acquire_entity_lock('provider_configuration', 'research_source_registry')
        # Serialize the original run with control_run; no scheduling occurs here.
        locked = m.CurationRun.objects.select_for_update().get(pk=record['id'])
        require_unchanged(record, m.CurationRun.objects.filter(pk=locked.pk).values().get())
        require_unchanged(expected['artifacts'], list(locked.artifacts.order_by('stage', 'unit').values()))
        require_unchanged(profile, current_profile_document())
        if m.CurationRun.objects.filter(profile_key=PROFILE_KEY, status__in=['running', 'waiting']).exists():
            raise ValueError('Candidate profile has an active run; do not change its execution budget')
        save_runtime_profile_document(updated, actor=actor, request_id=audit_request)
        after = current_profile_document()
        require_unchanged(updated, after)
        events = list(AuditEvent.objects.filter(request_id=audit_request).values())
        require_unchanged(record, m.CurationRun.objects.filter(pk=locked.pk).values().get())
    return write_receipt(LAB, 'corpus-output-transition', {'kind': 'explicit_candidate_profile_transition_no_dispatch',
        'before': before, 'checkpoint': checkpoint_ref, 'run_id': str(record['id']), 'request_id': expected['request_id'],
        'run_version': record['version'], 'reason': reason, 'audit_request_id': audit_request,
        'after_profile_document': after, 'audit_events': events, 'run_resumed': False, 'model_called': False,
        'follow_up': 'A must align trusted candidate config/allowlist with any new verified artifact, then create a fresh checkpoint with the same batch/bindings/request before explicit resume; old checkpoint must fail identity comparison.'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--checkpoint', required=True)
    parser.add_argument('--checkpoint-sha256', required=True)
    parser.add_argument('--output-tokens', required=True, type=int)
    parser.add_argument('--timeout-seconds', required=True, type=int)
    parser.add_argument('--compact-json', action='store_true')
    parser.add_argument('--expected-artifact', help='Exact B-verified native artifact; pins response identity and provenance together')
    parser.add_argument('--expected-model', choices=['Qwen3.5-4B-4bit', 'Qwen3.5-9B-4bit'],
        help='Explicit verified backend model name; requires --expected-artifact and preserves old run/artifacts')
    parser.add_argument('--json-mode', choices=['json_schema', 'json_object'])
    parser.add_argument('--reason', required=True)
    args = parser.parse_args()
    saved, ref = read_ref(args.checkpoint, args.checkpoint_sha256)
    config, actor, model, profile = setup(args.config)
    print(json.dumps(transition(saved, ref, actor=actor, model=model, profile=profile,
        output_tokens=args.output_tokens, timeout_seconds=args.timeout_seconds,
        compact_json=args.compact_json, reason=args.reason,
        expected_artifact=args.expected_artifact, expected_model=args.expected_model,
        json_mode=args.json_mode), ensure_ascii=False))

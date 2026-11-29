"""Output transition and compact wire contracts; no model or live-service traffic."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
from uuid import uuid4

import pytest
from ingestion.services.ai_client import AIInvalidOutput, structured_messages
from catalog.services import intelligence as engine
from catalog.services.intelligence_provider import prepare_call, fits_input, identity, SYSTEM, TASK
from tests.test_candidate_exact_compilation_budget import config, data
from tests.test_knowledge_core import source

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/stl_mcp'))
import transition_corpus_profile as transition_module
from candidate_run_state import PROFILE_KEY


def test_compact_changes_instructions_only_and_is_counted_in_the_exact_budget(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    base = config()
    compact = replace(base, max_output_tokens=8192, timeout=420,
        reasoning={**base.reasoning, 'compact_json': True})
    raw = data('chapter', [{'kind': 'paragraph', 'page_number': 1, 'start': 0, 'end': 8, 'text': '完整论据。反例。'}])
    old = prepare_call(base, 2, engine.ANALYSIS_PROMPT, raw, engine.ANALYSIS_SCHEMA)
    new = prepare_call(compact, 2, engine.ANALYSIS_PROMPT, raw, engine.ANALYSIS_SCHEMA)
    assert new[1:3] == old[1:3] and new[0].startswith(old[0]) and '不等于省略内容' in new[0]
    assert raw['ranges'][0]['text'] == '完整论据。反例。'
    assert identity(base) != identity(compact)
    for stage, packet, schema in [(2, raw, engine.ANALYSIS_SCHEMA),
            (None, {'context': '全量'}, {'type': 'object', 'properties': {}})]:
        prompt, prepared, adapted, _, _ = prepare_call(compact, stage, '完整任务', packet, schema)
        messages = structured_messages(config=compact, task=TASK, system_prompt=SYSTEM,
            document_text=prompt+'\n<source_data>'+json.dumps(prepared, ensure_ascii=False)+'</source_data>',
            schema=adapted, strict=True)
        ceiling = len(json.dumps({'messages': messages, 'schema': adapted}, ensure_ascii=False))
        assert fits_input(replace(compact, max_input_chars=ceiling), '完整任务', packet, schema, stage=stage)
        assert not fits_input(replace(compact, max_input_chars=ceiling-1), '完整任务', packet, schema, stage=stage)
    settings.INTELLIGENCE_CONTEXT_TOKENS = 8192
    assert not fits_input(compact, engine.ANALYSIS_PROMPT, raw, engine.ANALYSIS_SCHEMA, stage=2)
    with pytest.raises(AIInvalidOutput, match='布尔'):
        prepare_call(replace(base, reasoning={'compact_json': 'true'}), None, '', {}, {})


def candidate_document():
    from common.ai_runtime import _environment_profiles, validate_profile_document
    document = _environment_profiles()
    row = next(r for r in document['profiles'] if r['capability'] == 'curation_reasoning')
    row.update(key=PROFILE_KEY, provider='openai_compatible', model='fixture', enabled=True,
        max_output_tokens=4096, timeout_seconds=120, max_input_chars=24000,
        reasoning={'evidence_mode': 'source_span_ids_v2'})
    document['active']['curation_reasoning'] = PROFILE_KEY
    return validate_profile_document(document)


def test_dynamic_source_enum_reaches_actual_transport_budget_and_cache_key(settings):
    from ingestion.services.ai_client import AIClient, _validate_schema
    from catalog.services import intelligence_source_spans as protocol
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    cfg = replace(config(), reasoning={'evidence_mode': 'source_span_ids_v2', 'json_mode': 'json_schema'})
    raw = data('chapter', [{'kind': 'paragraph', 'page_number': 1, 'start': 0, 'end': 6, 'text': '论据甲。乙。'}])
    call = prepare_call(cfg, 2, engine.ANALYSIS_PROMPT, raw, engine.ANALYSIS_SCHEMA)
    prompt, packet, schema, _, _ = call
    messages = structured_messages(config=cfg, task=TASK, system_prompt=SYSTEM,
        document_text=prompt+'\n<source_data>'+json.dumps(packet, ensure_ascii=False)+'</source_data>',
        schema=schema, strict=True)
    payload, _ = AIClient(config=cfg)._request_payload(model=cfg.model, messages=messages, schema=schema, task=TASK)
    assert payload['response_format']['json_schema']['schema'] == schema
    field = schema['properties']['assertions']['items']['properties']['evidence']['items']['properties']['span_ids']
    assert field['items']['enum'] == ['s1', 's2']
    with pytest.raises(AIInvalidOutput):
        _validate_schema(['s2', 's3'], field)
    ceiling = len(json.dumps({'messages': messages, 'schema': schema}, ensure_ascii=False))
    assert fits_input(replace(cfg, max_input_chars=ceiling), engine.ANALYSIS_PROMPT, raw, engine.ANALYSIS_SCHEMA, stage=2)
    assert not fits_input(replace(cfg, max_input_chars=ceiling-1), engine.ANALYSIS_PROMPT, raw, engine.ANALYSIS_SCHEMA, stage=2)
    key = engine._model_call_key(2, raw, engine.ANALYSIS_PROMPT, engine.ANALYSIS_SCHEMA, cfg, call)
    altered = list(call); altered[2] = deepcopy(schema)
    altered[2]['properties']['assertions']['items']['properties']['evidence']['items']['properties']['span_ids']['items']['enum'].append('s3')
    assert engine._model_call_key(2, raw, engine.ANALYSIS_PROMPT, engine.ANALYSIS_SCHEMA, cfg, altered) != key
    revised = {**raw, 'revision': 'new-revision'}
    assert engine._model_call_key(2, revised, engine.ANALYSIS_PROMPT, engine.ANALYSIS_SCHEMA, cfg,
        prepare_call(cfg, 2, engine.ANALYSIS_PROMPT, revised, engine.ANALYSIS_SCHEMA)) == key
    assert identity(cfg)['source_id_constraints'] == protocol.CONSTRAINT_VERSION


def test_original_agent_remote_payloads_cannot_reuse_native_prepared_receipts(settings):
    from types import SimpleNamespace
    cfg = config()
    raw = data('chapter', [{'kind': 'paragraph', 'page_number': 1, 'start': 0, 'end': 2, 'text': '甲。'}])
    call = prepare_call(cfg, 2, engine.ANALYSIS_PROMPT, raw, engine.ANALYSIS_SCHEMA)
    keys = []
    for mode, setting, expected in [('provider', 'local', 'provider_local_prepared_v1'),
            ('agent', 'local', 'agent_original_payload_v1'), ('provider', 'remote', 'remote_original_payload_v1')]:
        settings.INTELLIGENCE_EXECUTION = setting
        actual = engine._execution_protocol(SimpleNamespace(execution_mode=mode))
        assert actual == expected
        prepared = call if actual == 'provider_local_prepared_v1' else None
        keys.append(engine._model_call_key(2, raw, engine.ANALYSIS_PROMPT, engine.ANALYSIS_SCHEMA,
            cfg, prepared, execution_protocol=actual))
    assert len(set(keys)) == 3


def test_transition_is_explicit_bounded_and_preserves_other_profiles():
    original = candidate_document(); snapshot = deepcopy(original)
    changed = transition_module.proposed_document(original, output_tokens=8192, timeout_seconds=420, compact_json=True)
    assert original == snapshot
    for a, b in zip(original['profiles'], changed['profiles']):
        if a['key'] != PROFILE_KEY:
            assert a == b
        else:
            assert set(k for k in a if a[k] != b[k]) == {'max_output_tokens', 'timeout_seconds', 'reasoning'}
            assert b['max_input_chars'] == 24000 and b['reasoning']['compact_json'] is True
    artifact = 'stl-native-'+'a'*64
    pinned = transition_module.proposed_document(original, output_tokens=8192, timeout_seconds=420,
        compact_json=True, expected_artifact=artifact, json_mode='json_schema')
    reasoning = next(r for r in pinned['profiles'] if r['key'] == PROFILE_KEY)['reasoning']
    assert reasoning['expected_artifact'] == reasoning['model_artifact'] == artifact
    assert reasoning['json_mode'] == 'json_schema'
    for output, timeout, compact in [(4096, 420, True), (8193, 420, True), (8192, 601, True), (8192, 420, 'true')]:
        with pytest.raises(ValueError):
            transition_module.proposed_document(original, output_tokens=output, timeout_seconds=timeout, compact_json=compact)


def test_explicit_native_model_transition_changes_wire_name_and_provenance_together():
    original = candidate_document(); snapshot = deepcopy(original)
    artifact = 'stl-native-' + 'b' * 64
    changed = transition_module.proposed_document(original, output_tokens=8192, timeout_seconds=420,
        compact_json=True, expected_artifact=artifact, expected_model='Qwen3.5-9B-4bit')
    row = next(r for r in changed['profiles'] if r['key'] == PROFILE_KEY)
    assert row['model'] == 'Qwen3.5-9B-4bit'
    assert row['reasoning']['expected_artifact'] == row['reasoning']['model_artifact'] == artifact
    assert row['max_input_chars'] == 24000 and row['reasoning']['evidence_mode'] == 'source_span_ids_v2'
    assert original == snapshot
    assert [r for r in changed['profiles'] if r['key'] != PROFILE_KEY] == [r for r in original['profiles'] if r['key'] != PROFILE_KEY]
    for name, identity in [('Qwen3.5-9B-4bit', None), ('unknown-model', artifact), (True, artifact)]:
        with pytest.raises(ValueError):
            transition_module.proposed_document(original, output_tokens=8192, timeout_seconds=420,
                compact_json=True, expected_artifact=identity, expected_model=name)


@pytest.mark.django_db
def test_audited_transition_retains_run_and_artifacts_and_rejects_stale_checkpoint(source, admin_user, tmp_path, monkeypatch):
    from catalog import models as m
    from ingestion.models import AuditEvent
    from common.ai_runtime import current_profile_document, PROFILE_SETTING_KEY
    profile = candidate_document()
    m.SiteSetting.objects.create(key=PROFILE_SETTING_KEY, value=profile, public=False, updated_by=admin_user)
    run = m.CurationRun.objects.create(work=source.asset.edition.work, edition=source.asset.edition,
        document_revision=source, created_by=admin_user, request_id=uuid4(), profile_key=PROFILE_KEY,
        plan_version=2, scope={'mode': 'whole'}, status='failed', error={'code': 'ai_invalid_output'})
    m.CurationArtifact.objects.create(run=run, stage=2, unit='window:0', status='failed',
        error={'code': 'AIInvalidOutput', 'message': '模型输出达到长度上限，本阶段未记为成功。'})
    record = m.CurationRun.objects.filter(pk=run.pk).values().get()
    artifacts = list(run.artifacts.order_by('stage', 'unit').values())
    saved = {'kind': 'corpus57_curation_checkpoint', 'actor_id': str(admin_user.pk), 'model_identity': {'fixture': True},
        'profile_document': profile, 'entries': [{'request_id': str(run.request_id), 'run_record': record, 'artifacts': artifacts}]}
    monkeypatch.setattr(transition_module, 'LAB', tmp_path)
    args = dict(actor=admin_user, model=saved['model_identity'], profile=profile,
        output_tokens=8192, timeout_seconds=420, compact_json=True, reason='Synthetic isolated length regression',
        expected_model='Qwen3.5-9B-4bit', expected_artifact='stl-native-'+'b'*64)
    receipt = transition_module.transition(saved, {'path': 'fixture', 'sha256': 'f'*64}, **args)
    assert Path(receipt['path']).is_file()
    assert m.CurationRun.objects.filter(pk=run.pk).values().get() == record
    assert list(run.artifacts.order_by('stage', 'unit').values()) == artifacts
    assert AuditEvent.objects.filter(action='ai_runtime_profiles_update').count() == 1
    assert next(r for r in current_profile_document()['profiles'] if r['key'] == PROFILE_KEY)['max_output_tokens'] == 8192
    assert next(r for r in current_profile_document()['profiles'] if r['key'] == PROFILE_KEY)['model'] == 'Qwen3.5-9B-4bit'
    with pytest.raises(ValueError, match='Checkpoint changed'):
        transition_module.transition(saved, {'path': 'fixture', 'sha256': 'f'*64}, **args)
    assert AuditEvent.objects.filter(action='ai_runtime_profiles_update').count() == 1

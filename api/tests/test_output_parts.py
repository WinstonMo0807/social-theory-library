"""Synthetic protocol fixtures only; no source-book answers or generation."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest
from rest_framework.exceptions import ValidationError
from catalog.services import intelligence as engine, intelligence_output_parts as parts
from catalog.services import intelligence_source_transport as transport
from ingestion.services.ai_client import AIClient, AIInvalidOutput, structured_messages
from tests.test_source_transport import opted, original


def plan(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    return parts.prepare_parts(opted(), engine.ANALYSIS_PROMPT, original(), engine.ANALYSIS_SCHEMA, focus_characters=12)


def responses(prepared):
    """Invented test labels are explicitly fixtures, never actual model output."""
    result = [{'summary': 'Synthetic fixture overview', 'questions': ['Synthetic question'],
        'methods': ['Synthetic method'], 'limitations': ['Synthetic limitation'], 'argument_role': 'Synthetic role',
        'covered_span_ids': prepared['source_span_ids']}]
    for part in prepared['parts'][1:]:
        result.append({'entities': [{'ref': 'e1', 'label': 'Synthetic identity', 'kind': 'person', 'definition': '', 'context': 'fixture'}],
            'assertions': [{'text': 'Synthetic assertion', 'predicate': 'fixture', 'expression': 'paraphrase',
                'claimant_ref': 'e1', 'subject_ref': '', 'object_ref': '', 'category': 'fixture', 'direction': 'directed',
                'conditions': {'other': 'Synthetic condition'}, 'participants': [{'role': 'quoted', 'entity_ref': 'e1'}],
                'evidence': [{'span_ids': [part['focus_span_ids'][0]], 'stance': 'qualifies'}]}],
            'covered_span_ids': part['focus_span_ids']})
    return result


def test_every_child_keeps_full_source_and_disjoint_focus_covers_all_spans(settings):
    prepared = plan(settings)
    assert len(prepared['parts']) > 2
    assert [key for child in prepared['parts'][1:] for key in child['focus_span_ids']] == prepared['source_span_ids']
    parent_schema = prepared['original_prepared_schema']
    assert set(prepared['parts'][0]['fields']) | set(prepared['parts'][1]['fields']) == set(parent_schema['properties'])
    for child in prepared['parts']:
        wire = deepcopy(child['packet'])
        wire.pop('output_partition')
        assert transport.restore(wire, prepared['canonical']) == prepared['canonical']
        assert sum(len(pair[1]) for _, group in wire['source_spans'] for pair in group) == prepared['source_characters']
        for field in child['fields']:
            assert child['schema']['properties'][field] == parent_schema['properties'][field]
        assert child['input_budget']['structured_characters'] <= opted().max_input_chars
    assert 'minItems' not in prepared['parts'][1]['schema']['properties']['assertions']


def test_full_assembly_preserves_all_fields_and_namespaces_refs_without_guessing_identity(settings):
    prepared = plan(settings)
    outputs = responses(prepared)
    before = deepcopy(outputs)
    merged = parts.assemble(prepared, outputs)
    wire, resolved = merged['wire_analysis'], merged['resolved_analysis']
    assert outputs == before
    assert wire['summary'] == outputs[0]['summary'] and wire['limitations'] == outputs[0]['limitations']
    assert len(wire['entities']) == len(prepared['parts']) - 1
    assert [e['ref'] for e in wire['entities']] == [f'e{i}' for i in range(1, len(wire['entities']) + 1)]
    # Identical labels in separate groups do not prove the same identity.
    for index, assertion in enumerate(wire['assertions'], 1):
        assert assertion['claimant_ref'] == assertion['participants'][0]['entity_ref'] == f'e{index}'
        assert assertion['conditions'] == {'other': 'Synthetic condition'}
        assert assertion['evidence'][0]['stance'] == 'qualifies'
    assert resolved['source_span_resolution']['characters'] == prepared['source_characters']
    assert merged['receipt']['all_parts_present'] and not merged['receipt']['source_entailment_and_semantic_coverage_accepted']


@pytest.mark.parametrize('case', ['missing_part', 'reordered_parts', 'missing_coverage', 'duplicate_coverage', 'changed_text', 'changed_condition'])
def test_partial_or_changed_plan_and_coverage_never_pass_as_complete(settings, case):
    prepared = plan(settings)
    outputs = responses(prepared)
    if case == 'missing_part': outputs.pop()
    elif case == 'reordered_parts': outputs[1], outputs[2] = outputs[2], outputs[1]
    elif case == 'missing_coverage': outputs[1].pop('covered_span_ids')
    elif case == 'duplicate_coverage': outputs[0]['covered_span_ids'] = [prepared['source_span_ids'][0]] * len(prepared['source_span_ids'])
    elif case == 'changed_text': prepared['canonical']['source_spans'][0]['text'] += 'changed'
    elif case == 'changed_condition': prepared['config_identity']['temperature'] = 0.7
    with pytest.raises((ValidationError, AIInvalidOutput)):
        parts.assemble(prepared, outputs)


def test_evidence_may_cross_group_boundaries_without_losing_later_counterevidence(settings):
    prepared = plan(settings)
    outputs = responses(prepared)
    later = prepared['parts'][-1]['focus_span_ids'][-1]
    outputs[1]['assertions'][0]['evidence'].append({'span_ids': [later], 'stance': 'opposes'})
    result = parts.assemble(prepared, outputs)
    assert result['wire_analysis']['assertions'][0]['evidence'][-1] == {'span_ids': [later], 'stance': 'opposes'}
    assert result['resolved_analysis']['assertions'][0]['evidence'][-1]['stance'] == 'opposes'


def test_wrong_group_evidence_missing_roles_and_original_six_span_limit_fail(settings):
    prepared = plan(settings)
    outputs = responses(prepared)
    outputs[-1]['assertions'][0]['evidence'].append({'span_ids': [prepared['source_span_ids'][0]], 'stance': 'context'})
    with pytest.raises(ValidationError, match='最早'):
        parts.assemble(prepared, outputs)
    outputs = responses(prepared)
    outputs[1]['assertions'][0].pop('claimant_ref')
    with pytest.raises(AIInvalidOutput): parts.assemble(prepared, outputs)
    outputs = responses(prepared)
    outputs[1]['assertions'][0]['evidence'][0]['span_ids'] = prepared['source_span_ids'][:7]
    assert len(outputs[1]['assertions'][0]['evidence'][0]['span_ids']) == 7
    with pytest.raises(AIInvalidOutput): parts.assemble(prepared, outputs)


def test_empty_supported_output_is_allowed_but_not_marked_semantic_success(settings):
    prepared = plan(settings)
    outputs = responses(prepared)
    for output in outputs[1:]: output.update(entities=[], assertions=[])
    merged = parts.assemble(prepared, outputs)
    assert merged['wire_analysis']['assertions'] == [] and merged['wire_analysis']['entities'] == []
    assert merged['receipt']['source_entailment_and_semantic_coverage_accepted'] is False


def test_long_indivisible_span_and_page_order_are_preserved(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    source = {'ranges': [{'page_number': 1, 'start': 20, 'end': 1220, 'text': '甲' * 1200}]}
    prepared = parts.prepare_parts(opted(), engine.ANALYSIS_PROMPT, source, engine.ANALYSIS_SCHEMA, focus_characters=30)
    assert [len(s['text']) for s in prepared['canonical']['source_spans']] == [1000, 200]
    assert len(prepared['parts']) == 3 and prepared['source_characters'] == 1200


def test_all_parts_preflight_same_request_as_actual_AIClient_entry(settings, monkeypatch):
    prepared = plan(settings)
    cfg = opted()
    observed = []
    def capture(client, **kwargs):
        assert kwargs.pop('prompt_version') == parts.VERSION and kwargs['strict'] is True
        schema, task = kwargs['schema'], kwargs['task']
        messages = structured_messages(config=client.config, **kwargs)
        observed.append(client._request_payload(model=client.config.model, messages=messages, schema=schema, task=task))
        return None
    monkeypatch.setattr(AIClient, 'generate_json', capture)
    for index in range(len(prepared['parts'])):
        frozen = parts.request_payload(prepared, index, cfg)
        parts.call_part(prepared, index, cfg)
        assert frozen == observed[-1]
    with pytest.raises(ValidationError):
        parts.call_part(prepared, 0, replace(cfg, temperature=0.7))
    with pytest.raises(AIInvalidOutput):
        parts.prepare_parts(replace(cfg, max_input_chars=100), engine.ANALYSIS_PROMPT, original(), engine.ANALYSIS_SCHEMA, focus_characters=12)


@pytest.mark.parametrize('limit', [None, True, 0, -1, 1.5, '800'])
def test_invalid_grouping_rejected_before_any_call(limit, settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    with pytest.raises(ValidationError):
        parts.prepare_parts(opted(), engine.ANALYSIS_PROMPT, original(), engine.ANALYSIS_SCHEMA, focus_characters=limit)

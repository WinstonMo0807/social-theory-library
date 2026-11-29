"""Lossless model view and shared planning/dispatch contracts; no model calls."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError

from catalog.services import intelligence as engine, intelligence_provider as provider
from catalog.services import intelligence_source_spans as protocol, intelligence_source_transport as transport
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIClient, AIInvalidOutput, structured_messages
from tests.test_candidate_exact_compilation_budget import config, data, node


def opted():
    cfg = config()
    return replace(cfg, reasoning={**cfg.reasoning, 'source_transport': transport.VERSION})


def original():
    texts = ['甲\n\n乙。😀？e\u0301！', 'Second page.\n\n完整原文。', '同页不同范围。']
    return data('chapter', [{'page_number': page, 'start': start, 'end': start + len(text), 'text': text}
        for page, start, text in zip([2, 3, 3], [7, 10, 60], texts)])


def canonical():
    return protocol.prepare(original(), engine.ANALYSIS_SCHEMA, entity_references=True)[0]


def test_roundtrip_preserves_every_character_page_offset_metadata_and_schema():
    source, schema = original(), deepcopy(engine.ANALYSIS_SCHEMA)
    before = deepcopy((source, schema))
    call = provider.prepare_call(opted(), 2, engine.ANALYSIS_PROMPT, source, schema)
    prompt, wire, adapted, resolver, _ = call
    packet, expected_schema = protocol.prepare(source, schema, entity_references=True)
    assert transport.restore(wire, packet) == packet
    assert (source, schema) == before
    assert wire['evidence_protocol'] == protocol.REFERENCE_VERSION
    assert wire['source_transport'] == {'version': transport.VERSION, 'canonical_packet_hash': digest(packet)}
    assert adapted == expected_schema
    ids = adapted['properties']['assertions']['items']['properties']['evidence']['items']['properties']['span_ids']
    assert ids['items']['enum'] == [span['id'] for span in packet['source_spans']]
    assert ids['minItems'] == 1 and ids['maxItems'] == 6
    assert resolver.keywords['packet'] == packet and resolver.keywords['packet'] is not wire
    assert ''.join(pair[1] for _, pairs in wire['source_spans'] for pair in pairs) == ''.join(r['text'] for r in source['ranges'])
    output = {'entities': [], 'assertions': [{'claimant_ref': '', 'subject_ref': '', 'object_ref': '',
        'evidence': [{'span_ids': [packet['source_spans'][-1]['id']], 'stance': 'qualifies'}]}]}
    assert resolver(output) == protocol.resolve(output, packet)
    wire['source_spans'][0][1][0][1] = 'mutated caller view'
    assert resolver(output)['source_span_resolution']['packet_hash'] == digest(packet)


def damage(wire, case):
    pairs = wire['source_spans'][0][1]
    if case == 'missing_span': pairs.pop()
    elif case == 'duplicate_span': pairs.insert(0, deepcopy(pairs[0]))
    elif case == 'reordered_span': pairs[0], pairs[1] = pairs[1], pairs[0]
    elif case == 'changed_text': pairs[0][1] += '字'
    elif case == 'unknown_id': pairs[0][0] = 's99999'
    elif case == 'missing_pair_field': pairs[0].pop()
    elif case == 'extra_pair_field': pairs[0].append(0)
    elif case == 'wrong_pair_type': pairs[0][0] = 1
    elif case == 'changed_page': wire['source_spans'][0][0] += 1
    elif case == 'bool_page': wire['source_spans'][0][0] = True
    elif case == 'missing_group_field': wire['source_spans'][0].pop()
    elif case == 'empty_group': pairs.clear()
    elif case == 'split_same_page': wire['source_spans'].insert(1, [wire['source_spans'][0][0], [pairs.pop()]])
    elif case == 'reordered_pages': wire['source_spans'].reverse()
    elif case == 'missing_metadata': wire.pop('revision')
    elif case == 'changed_metadata': wire['revision'] = 'another-revision'
    elif case == 'extra_metadata': wire['unbound'] = 'value'
    elif case == 'changed_hash': wire['source_transport']['canonical_packet_hash'] = '0' * 64
    elif case == 'changed_version': wire['source_transport']['version'] = 'unknown'
    elif case == 'missing_binding': wire.pop('source_transport')
    elif case == 'extra_binding': wire['source_transport']['extra'] = True
    elif case == 'missing_sources': wire.pop('source_spans')
    else: raise AssertionError(case)


@pytest.mark.parametrize('case', ['missing_span', 'duplicate_span', 'reordered_span', 'changed_text',
    'unknown_id', 'missing_pair_field', 'extra_pair_field', 'wrong_pair_type', 'changed_page', 'bool_page',
    'missing_group_field', 'empty_group', 'split_same_page', 'reordered_pages', 'missing_metadata',
    'changed_metadata', 'extra_metadata', 'changed_hash', 'changed_version', 'missing_binding',
    'extra_binding', 'missing_sources'])
def test_corrupt_or_incomplete_transport_is_rejected(case):
    packet = canonical()
    wire = transport.prepare(packet)
    damage(wire, case)
    with pytest.raises(ValidationError):
        transport.restore(wire, packet)


@pytest.mark.parametrize('case', ['missing_offset', 'duplicate_id', 'wrong_length', 'bool_offset', 'empty'])
def test_incomplete_or_ambiguous_canonical_dictionary_is_rejected(case):
    packet = canonical()
    if case == 'missing_offset': packet['source_spans'][0].pop('start')
    elif case == 'duplicate_id': packet['source_spans'][1]['id'] = packet['source_spans'][0]['id']
    elif case == 'wrong_length': packet['source_spans'][0]['end'] += 1
    elif case == 'bool_offset': packet['source_spans'][0]['start'] = False
    elif case == 'empty': packet['source_spans'] = []
    with pytest.raises(ValidationError):
        transport.prepare(packet)


@pytest.mark.parametrize('value', [None, '', False, [], {}, 'unknown', ' source_spans_page_pairs_v1 '])
def test_direct_configuration_rejects_invalid_explicit_transport(value):
    cfg = replace(config(), reasoning={**config().reasoning, 'source_transport': value})
    with pytest.raises(AIInvalidOutput, match='source_transport'):
        provider.prepare_call(cfg, 2, '', original(), engine.ANALYSIS_SCHEMA)


@pytest.mark.parametrize('reasoning', [
    {' source_transport ': transport.VERSION},
    {'source_transport': transport.VERSION, ' source_transport ': transport.VERSION},
    {'source_transport': transport.VERSION, **{f'option{i}': i for i in range(12)}},
    {'source_transport': transport.VERSION},
])
def test_direct_configuration_does_not_silently_ignore_transport(reasoning):
    with pytest.raises(AIInvalidOutput, match='source_transport'):
        provider.prepare_call(replace(config(), reasoning=reasoning), 2, '', original(), engine.ANALYSIS_SCHEMA)


@pytest.mark.parametrize('mode', ['source_span_ids_v1', 'source_span_ids_v2'])
def test_default_wire_and_resolver_remain_byte_equivalent(mode, settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    cfg = replace(config(), reasoning={'evidence_mode': mode})
    packet, adapted = protocol.prepare(original(), engine.ANALYSIS_SCHEMA, entity_references=mode.endswith('v2'))
    expected_prompt = protocol.REFERENCE_PROMPT if mode.endswith('v2') else protocol.PROMPT
    call = provider.prepare_call(cfg, 2, engine.ANALYSIS_PROMPT, original(), engine.ANALYSIS_SCHEMA)
    assert json.dumps(call[:3], ensure_ascii=False).encode() == json.dumps((expected_prompt, packet, adapted), ensure_ascii=False).encode()
    assert call[3].keywords['packet'] == packet and 'source_transport' not in packet


def test_other_stages_and_existing_wiki_schema_are_unchanged():
    from catalog.services.knowledge_compilation_plan import wiki_schema
    for stage in (None, 1, 3, 5, 6):
        packet = {'assertions': [], 'existing_blocks': [], 'context': '完整语境'}
        old = provider.prepare_call(config(), stage, 'original prompt', packet, wiki_schema())
        new = provider.prepare_call(opted(), stage, 'original prompt', packet, wiki_schema())
        assert new[:3] == old[:3] and new[4] == old[4]
        if old[3]: assert new[3].keywords == old[3].keywords


def test_actual_map_and_budget_use_identical_prepared_messages(monkeypatch, settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    cfg = opted()
    planned, dispatched = [], []
    def budget(**kwargs):
        result = structured_messages(**kwargs)
        planned.append(result)
        return result
    def generate(client, **kwargs):
        kwargs.pop('prompt_version')
        assert kwargs.pop('replan_on_length')
        result = structured_messages(config=client.config, **kwargs)
        dispatched.append(result)
        return result
    monkeypatch.setattr(provider, 'structured_messages', budget)
    monkeypatch.setattr(AIClient, 'generate_json', generate)
    assert provider.fits_input(cfg, engine.ANALYSIS_PROMPT, original(), engine.ANALYSIS_SCHEMA, stage=2)
    prompt, packet, schema, _, _ = provider.prepare_call(cfg, 2, engine.ANALYSIS_PROMPT, original(), engine.ANALYSIS_SCHEMA)
    provider.map_analysis(cfg, prompt, json.dumps(packet, ensure_ascii=False), schema)
    assert planned == dispatched and len(dispatched) == 1
    cost = len(json.dumps({'messages': dispatched[0], 'schema': schema}, ensure_ascii=False))
    assert not provider.fits_input(replace(cfg, max_input_chars=cost - 1), engine.ANALYSIS_PROMPT,
        original(), engine.ANALYSIS_SCHEMA, stage=2)
    assert provider.fits_input(replace(cfg, max_input_chars=cost), engine.ANALYSIS_PROMPT,
        original(), engine.ANALYSIS_SCHEMA, stage=2)


def test_window_planner_preserves_full_source_and_uses_real_transport_budget(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 20000
    cfg = replace(opted(), max_input_chars=8500)
    texts = ['原文。条件？😀！' * 100, '相反解释。限定。' * 100]
    planned = list(engine.windows([node('one', texts[0], 1), node('two', texts[1], 2)], cfg, data_for_window=data))
    assert len(planned) > 1
    rows = [row for _, window in planned for row in window]
    assert [r['node_id'] for r in rows if r['node_complete']] == ['one', 'two']
    for page, text in enumerate(texts, 1):
        same_page = [r for r in rows if r['page_number'] == page]
        assert ''.join(r['text'] for r in same_page) == text
        assert same_page[0]['start'] == 0 and same_page[-1]['end'] == len(text)
        assert all(a['end'] == b['start'] for a, b in zip(same_page, same_page[1:]))
    for chapter, ranges in planned:
        assert provider.fits_input(cfg, engine.ANALYSIS_PROMPT, data(chapter, engine.source_rows(ranges)),
            engine.ANALYSIS_SCHEMA, stage=2)


def test_model_and_plan_cache_bind_transport_and_canonical_offsets():
    packet = original()
    old = provider.prepare_call(config(), 2, engine.ANALYSIS_PROMPT, packet, engine.ANALYSIS_SCHEMA)
    new = provider.prepare_call(opted(), 2, engine.ANALYSIS_PROMPT, packet, engine.ANALYSIS_SCHEMA)
    def key(cfg, source, call):
        return engine._model_call_key(2, source, engine.ANALYSIS_PROMPT, engine.ANALYSIS_SCHEMA, cfg, call)
    assert key(config(), packet, old) != key(opted(), packet, new)
    moved = deepcopy(packet)
    for row in moved['ranges']:
        row['start'] += 1
        row['end'] += 1
    changed = provider.prepare_call(opted(), 2, engine.ANALYSIS_PROMPT, moved, engine.ANALYSIS_SCHEMA)
    assert changed[1]['source_spans'] == new[1]['source_spans']
    assert key(opted(), moved, changed) != key(opted(), packet, new)
    run, structure = SimpleNamespace(scope={'mode': 'whole'}), SimpleNamespace(input_hash='fixed', parser_version='fixture')
    assert engine._analysis_plan_hash(run, config(), structure) != engine._analysis_plan_hash(run, opted(), structure)


def test_original_evidence_validation_rejects_unknown_mixed_and_over_six_ids():
    source = data('chapter', [{'page_number': 1, 'start': 0, 'end': 20, 'text': '短。' * 10}])
    resolver = provider.prepare_call(opted(), 2, '', source, engine.ANALYSIS_SCHEMA)[3]
    for ids in (['s999'], ['s1', 's999'], ['s1'] * 7, [f's{i}' for i in range(1, 8)]):
        with pytest.raises(ValidationError):
            resolver({'entities': [], 'assertions': [{'claimant_ref': '', 'subject_ref': '', 'object_ref': '',
                'evidence': [{'span_ids': ids, 'stance': 'supports'}]}]})

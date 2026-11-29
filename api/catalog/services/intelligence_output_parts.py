"""Explicit candidate experiment: split output duties, retain the entire source.

No profile or existing compilation route enables this module. A caller must
prepare a new condition, retain every actual part response, and review semantics.
Coverage receipts prove accounting, never that a model understood the source.
"""
from copy import deepcopy
import json

from rest_framework.exceptions import ValidationError

from catalog.services import intelligence_provider as provider
from catalog.services import intelligence_source_spans as spans_protocol
from catalog.services import intelligence_source_transport as transport
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIClient, _validate_schema, structured_messages

VERSION = 'source_span_output_parts_v1'
OVERVIEW = ('本次仅输出全窗口的概述字段。完整阅读全部source_spans，保留问题、方法、论证发展、'
    '限制和反证；不输出entities或assertions。covered_span_ids按原次序列出本次已检查的全部句段。'
    '此列表只记录检查范围，不代表每个句段都支持概述，也不表示全书已完成。')
CANDIDATES = ('本次仅输出entities和assertions，负责output_partition.focus_span_ids指定的句段。'
    '完整source_spans仍是上下文：跨组的归属、指代、条件、否定和反证必须一并阅读、需要时引用。'
    '一项陈述归给其全部实际evidence中原文次序最早的span所在组；该span不在本组则留给对应组，'
    '不能为归组而增加无关引用或删除必要证据。实体保留本组实际出现的身份及陈述所需的上下文身份，'
    '不补源外定义。同名但身份未定的实体不得擅自合并。'
    'covered_span_ids按focus_span_ids的原次序列出已检查句段；不足以提出候选可保留空数组，'
    '不能为填满输出造条目。各项原字段、条件、反证、参与者和引用要求全部保持。')


def _seal(plan):
    return digest({key: value for key, value in plan.items() if key != 'plan_hash'})


def _messages(config, part):
    return structured_messages(config=config, task=provider.TASK, system_prompt=provider.SYSTEM,
        document_text=part['prompt'] + '\n<source_data>' + json.dumps(part['packet'], ensure_ascii=False) + '</source_data>',
        schema=part['schema'], strict=True)


def prepare_parts(config, prompt, data, schema, *, focus_characters):
    """Prepare and budget every part before any model call; never split a span."""
    if type(focus_characters) is not int or focus_characters < 1:
        raise ValidationError('输出分组须显式给出正整数字符目标。')
    if ((config.reasoning or {}).get('evidence_mode') != spans_protocol.REFERENCE_VERSION
            or not transport.configured(config.reasoning or {})):
        raise ValidationError('此独立条件须显式采用v2来源ID和无损page_pairs表示。')
    actual_prompt, wire, adapted, resolver, _ = provider.prepare_call(config, 2, prompt, data, schema)
    canonical = deepcopy(resolver.keywords['packet'])
    transport.restore(wire, canonical)
    source_spans = canonical['source_spans']
    groups, group, size = [], [], 0
    for span in source_spans:
        if group and size + len(span['text']) > focus_characters:
            groups.append(group)
            group, size = [], 0
        group.append(span['id'])
        size += len(span['text'])
    groups.append(group)
    all_ids = [span['id'] for span in source_spans]
    assert [key for group in groups for key in group] == all_ids
    parent_hash = digest([VERSION, provider.identity(config), config.timeout, canonical, adapted, actual_prompt, focus_characters])
    metadata_fields = [key for key in adapted['properties'] if key not in {'entities', 'assertions'}]
    parts = []
    for index, focus in enumerate([all_ids, *groups]):
        fields = metadata_fields if index == 0 else ['entities', 'assertions']
        selected = {key: deepcopy(adapted['properties'][key]) for key in fields}
        selected['covered_span_ids'] = {'type': 'array', 'minItems': len(focus), 'maxItems': len(focus),
            'items': {'type': 'string', 'enum': focus}}
        part_schema = {'type': 'object', 'additionalProperties': False,
            'properties': selected, 'required': [key for key in adapted['required'] if key in fields] + ['covered_span_ids']}
        packet = deepcopy(wire)
        packet['output_partition'] = {'version': VERSION, 'parent_hash': parent_hash,
            'part_id': 'overview' if index == 0 else f'candidates:{index}', 'focus_span_ids': focus}
        part = {'part_id': packet['output_partition']['part_id'], 'fields': fields, 'focus_span_ids': focus,
            'prompt': actual_prompt + (OVERVIEW if index == 0 else CANDIDATES), 'packet': packet, 'schema': part_schema}
        messages = _messages(config, part)
        counted = json.dumps({'messages': messages, 'schema': part_schema}, ensure_ascii=False)
        part['input_budget'] = {'structured_characters': len(counted), 'utf8_bytes_plus_output': len(counted.encode()) + config.max_output_tokens}
        part['call_hash'] = digest([VERSION, parent_hash, part['part_id'], messages, part_schema])
        parts.append(part)
    plan = {'version': VERSION, 'parent_hash': parent_hash, 'config_identity': provider.identity(config),
        'timeout_seconds': config.timeout, 'focus_character_target': focus_characters,
        'original_source': deepcopy(data), 'canonical': canonical, 'original_prepared_schema': adapted,
        'parts': parts, 'source_span_ids': all_ids, 'source_characters': sum(len(span['text']) for span in source_spans),
        'candidate_part_count': len(groups), 'all_source_present_in_every_call': True}
    plan['plan_hash'] = _seal(plan)
    return plan


def verify_plan(plan, config=None):
    if plan.get('version') != VERSION or plan.get('plan_hash') != _seal(plan):
        raise ValidationError('输出分工计划摘要不符，不能续用或重组来源。')
    if config is not None and (provider.identity(config) != plan['config_identity'] or config.timeout != plan['timeout_seconds']):
        raise ValidationError('输出分工执行条件与冻结计划不符。')
    return plan


def request_payload(plan, part_index, config):
    """The exact same messages/schema for offline freezing and real dispatch."""
    verify_plan(plan, config)
    part = plan['parts'][part_index]
    messages = _messages(config, part)
    return AIClient(config)._request_payload(model=config.model, messages=messages, schema=part['schema'], task=provider.TASK)


def call_part(plan, part_index, config):
    """One explicit real call; caller must preserve its full HTTP/response receipt."""
    verify_plan(plan, config)
    part = plan['parts'][part_index]
    # AIClient retains strict budget/identity/schema/length guards and one attempt.
    return AIClient(config).generate_json(task=provider.TASK, system_prompt=provider.SYSTEM,
        document_text=part['prompt'] + '\n<source_data>' + json.dumps(part['packet'], ensure_ascii=False) + '</source_data>',
        schema=part['schema'], prompt_version=VERSION, strict=True)


def validate_part(plan, part_index, output):
    verify_plan(plan)
    part = plan['parts'][part_index]
    _validate_schema(output, part['schema'])
    if set(output) - set(part['fields']) - {'covered_span_ids'} or output.get('covered_span_ids') != part['focus_span_ids']:
        raise ValidationError('输出分组字段或句段检查顺序缺失、重复或改变。')
    if part_index:
        spans_protocol.resolve(output, plan['canonical'])  # All existing entity/evidence guards.
        order = {key: index for index, key in enumerate(plan['source_span_ids'])}
        for statement in output['assertions']:
            ids = [key for evidence in statement['evidence'] for key in evidence['span_ids']]
            earliest = min(ids, key=order.__getitem__)
            if earliest not in part['focus_span_ids']:
                raise ValidationError('陈述不属于本组最早依据句段，不能跨组重复接纳。')
    return output


def assemble(plan, outputs):
    """All-or-nothing assembly; namespace local refs without merging identities."""
    verify_plan(plan)
    if not isinstance(outputs, list) or len(outputs) != len(plan['parts']):
        raise ValidationError('输出分组尚未全部完成，不能把部分结果作为完整窗口。')
    for index, output in enumerate(outputs):
        validate_part(plan, index, output)
    result = {key: deepcopy(value) for key, value in outputs[0].items() if key != 'covered_span_ids'}
    result.update(entities=[], assertions=[])
    mappings, next_id = [], 1
    for index, output in enumerate(outputs[1:], 1):
        refs = {}
        for entity in output['entities']:
            local = entity['ref']
            if local not in refs:
                refs[local] = f'e{next_id}'
                next_id += 1
            result['entities'].append({**deepcopy(entity), 'ref': refs[local]})
        for statement in output['assertions']:
            item = deepcopy(statement)
            for role in ['claimant_ref', 'subject_ref', 'object_ref']:
                item[role] = refs[item[role]] if item[role] else ''
            for participant in item.get('participants', []):
                participant['entity_ref'] = refs[participant['entity_ref']] if participant['entity_ref'] else ''
            result['assertions'].append(item)
        mappings.append({'part_id': plan['parts'][index]['part_id'], 'entity_refs': refs})
    _validate_schema(result, plan['original_prepared_schema'])
    resolved = spans_protocol.resolve(result, plan['canonical'])
    from catalog.services.intelligence import validate_analysis
    validate_analysis(resolved, plan['original_source']['ranges'])
    return {'wire_analysis': result, 'resolved_analysis': resolved,
        'receipt': {'version': VERSION, 'plan_hash': plan['plan_hash'], 'parent_hash': plan['parent_hash'],
            'parts': [{'part_id': part['part_id'], 'call_hash': part['call_hash'], 'output_hash': digest(output),
                'covered_span_ids': output['covered_span_ids']} for part, output in zip(plan['parts'], outputs)],
            'entity_reference_maps': mappings, 'all_parts_present': True,
            'source_entailment_and_semantic_coverage_accepted': False, 'human_reviewed': False}}

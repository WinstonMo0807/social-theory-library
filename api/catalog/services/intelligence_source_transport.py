"""Opt-in model view; canonical source spans remain the evidence authority."""
from copy import deepcopy

from rest_framework.exceptions import ValidationError

from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIInvalidOutput

VERSION = 'source_spans_page_pairs_v1'
PROMPT = ('source_spans按原顺序表示为[PDF页序,[[id,text],...]]；'
    '每个id仍绑定服务端完整句段字典及原始偏移。逐项读取全部原文，'
    '输出evidence.span_ids仍使用这些原id。')


def configured(reasoning):
    """Also validate direct AIConfiguration callers that bypass profile parsing."""
    entries = [(key, value) for key, value in reasoning.items()
        if isinstance(key, str) and key.strip() == 'source_transport']
    if not entries:
        return False
    if (len(entries) != 1 or entries[0][0] != 'source_transport'
            or type(entries[0][1]) is not str or entries[0][1] != VERSION
            or len(reasoning) > 12):
        raise AIInvalidOutput('source_transport须为明确的source_spans_page_pairs_v1，且reasoning不得超过12项。')
    return True


def _spans(canonical):
    spans = canonical.get('source_spans')
    if (not isinstance(spans, list) or not spans or 'source_transport' in canonical
            or canonical.get('evidence_protocol') not in {'source_span_ids_v1', 'source_span_ids_v2'}):
        raise ValidationError('来源传输缺少完整原始句段字典。')
    seen = set()
    for span in spans:
        if (not isinstance(span, dict) or set(span) != {'id', 'page_number', 'start', 'end', 'text'}
                or not isinstance(span['id'], str) or not span['id'] or span['id'] in seen
                or type(span['page_number']) is not int or span['page_number'] < 1
                or type(span['start']) is not int or type(span['end']) is not int
                or span['start'] < 0 or not isinstance(span['text'], str) or not span['text']
                or span['end'] - span['start'] != len(span['text'])):
            raise ValidationError('来源传输的原始句段字段、身份或偏移无效。')
        seen.add(span['id'])
    return spans


def restore(wire, canonical):
    """Reject any changed character, ID, order, page, metadata or binding."""
    spans = _spans(canonical)
    manifest = {'version': VERSION, 'canonical_packet_hash': digest(canonical)}
    if (not isinstance(wire, dict) or set(wire) != set(canonical) | {'source_transport'}
            or wire['source_transport'] != manifest or not isinstance(wire['source_spans'], list)):
        raise ValidationError('来源传输版本、字段或原始字典摘要不符。')
    restored = deepcopy(wire)
    restored.pop('source_transport')
    rows, previous_page = [], None
    for group in wire['source_spans']:
        if (not isinstance(group, list) or len(group) != 2 or type(group[0]) is not int
                or group[0] < 1 or group[0] == previous_page
                or not isinstance(group[1], list) or not group[1]):
            raise ValidationError('来源传输页分组无效或被拆改。')
        page, pairs = group
        previous_page = page
        for pair in pairs:
            if (not isinstance(pair, list) or len(pair) != 2
                    or not all(isinstance(value, str) for value in pair) or len(rows) >= len(spans)):
                raise ValidationError('来源传输句段字段缺失或多余。')
            span = spans[len(rows)]
            if page != span['page_number'] or pair != [span['id'], span['text']]:
                raise ValidationError('来源传输句段缺失、重复、乱序、改字或改页。')
            rows.append(deepcopy(span))
    restored['source_spans'] = rows
    if digest(restored) != manifest['canonical_packet_hash']:
        raise ValidationError('来源传输未完整还原原始字典。')
    return restored


def prepare(canonical):
    spans = _spans(canonical)
    wire, groups = deepcopy(canonical), []
    for span in spans:
        if not groups or groups[-1][0] != span['page_number']:
            groups.append([span['page_number'], []])
        groups[-1][1].append([span['id'], span['text']])
    wire['source_spans'] = groups
    wire['source_transport'] = {'version': VERSION, 'canonical_packet_hash': digest(canonical)}
    restore(wire, canonical)
    return wire

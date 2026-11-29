"""Synthetic ranges: exact native payload budgets and lossless window boundaries."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError
from common.docetl_map import run_map
from ingestion.services.ai_client import AIConfiguration, structured_messages
from catalog.services import intelligence as engine
from catalog.services.intelligence_provider import fits_input, prepare_call, SYSTEM, TASK
from catalog.services.knowledge_compilation_plan import wiki_inputs, wiki_schema, WIKI_PROMPT


def config():
    return AIConfiguration(provider='openai_compatible', base_url='http://127.0.0.1:8093', api_key='fixture',
        metadata_model='fixture', classifier_model='fixture', vision_model='fixture', timeout=120,
        max_concurrency=1, max_input_chars=24000, allowed_hosts=('127.0.0.1',), model='fixture',
        max_output_tokens=4096, reasoning={'evidence_mode':'source_span_ids_v2'})


def data(chapter, ranges):
    return {'revision':'synthetic-revision', 'work_id':'synthetic-work', 'work_title':'Synthetic fixture',
        'parser_version':'fixture-parser', 'chapter_path':[chapter], 'ranges':ranges}


def node(key, text, page_number=1):
    page = SimpleNamespace(page_number=page_number, text=text)
    segment = SimpleNamespace(start=0, end=len(text), page=page)
    return SimpleNamespace(pk=key, kind='paragraph', parent_id='chapter',
        segments=SimpleNamespace(all=lambda:[segment]))


def assert_actual_call_fits(cfg, stage, prompt, packet, schema):
    actual_prompt, actual_data, actual_schema, _, _ = prepare_call(cfg, stage, prompt, packet, schema)
    # The real adapter constructs this exact text; only budget computation is invoked.
    return run_map(cfg.model, actual_prompt, json.dumps(actual_data, ensure_ascii=False), actual_schema,
        lambda text: structured_messages(config=cfg, task=TASK, system_prompt=SYSTEM,
            document_text=text, schema=actual_schema, strict=True))


def test_dense_sentence_expansion_splits_without_missing_or_duplicate_characters(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS=65536
    cfg=config()
    text=('短句。否定。条件？😀！' * 400)
    original=data('chapter',[{'kind':'paragraph','page_number':1,'start':0,'end':len(text),'text':text}])
    assert fits_input(cfg,engine.ANALYSIS_PROMPT,original,engine.ANALYSIS_SCHEMA)
    assert not fits_input(cfg,engine.ANALYSIS_PROMPT,original,engine.ANALYSIS_SCHEMA,stage=2)
    planned=list(engine.windows([node('one',text)],cfg,data_for_window=data))
    assert len(planned)>1
    rows=[r for _,ranges in planned for r in ranges]
    assert rows[0]['start']==0 and rows[-1]['end']==len(text)
    assert all(a['end']==b['start'] for a,b in zip(rows,rows[1:]))
    assert ''.join(r['text'] for r in rows)==text
    assert sum(r['node_complete'] for r in rows)==1
    for chapter,ranges in planned:
        assert_actual_call_fits(cfg,2,engine.ANALYSIS_PROMPT,data(chapter,engine.source_rows(ranges)),engine.ANALYSIS_SCHEMA)


def test_utf8_context_ceiling_and_page_order_remain_enforced(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS=10000
    cfg=replace(config(),max_input_chars=100000,max_output_tokens=2048)
    texts=['连续中文😀' * 800,'第二页' * 700]
    planned=list(engine.windows([node('one',texts[0]),node('two',texts[1],2)],cfg,data_for_window=data))
    for number,text in enumerate(texts,1):
        rows=[r for _,ranges in planned for r in ranges if r['page_number']==number]
        assert ''.join(r['text'] for r in rows)==text
        assert rows[0]['start']==0 and rows[-1]['end']==len(text)
    assert [r['page_number'] for _,ranges in planned for r in ranges]==sorted(
        r['page_number'] for _,ranges in planned for r in ranges)
    for chapter,ranges in planned:
        assert_actual_call_fits(cfg,2,engine.ANALYSIS_PROMPT,data(chapter,engine.source_rows(ranges)),engine.ANALYSIS_SCHEMA)


def test_single_character_and_required_schema_cannot_bypass_budget(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS=65536
    with pytest.raises(ValidationError):
        list(engine.windows([node('one','字')],replace(config(),max_input_chars=100),data_for_window=data))


def test_existing_long_paragraph_coverage_with_exact_packet_planner(settings):
    # Preserve the existing knowledge-tree evolution test's text and coverage
    # assertions; the planner now requires actual call metadata/configuration.
    settings.INTELLIGENCE_CONTEXT_TOKENS=65536
    text='长段落😀。'*1800
    cfg=replace(config(),max_input_chars=16000)
    planned=list(engine.windows([node('long',text)],cfg,data_for_window=data))
    rows=[row for _,window in planned for row in window]
    assert len(rows)>1 and ''.join(row['text'] for row in rows)==text
    assert all(left['end']==right['start'] for left,right in zip(rows,rows[1:]))
    assert sum(row['node_complete'] for row in rows)==1 and rows[-1]['node_complete']
    for chapter,ranges in planned:
        assert_actual_call_fits(cfg,2,engine.ANALYSIS_PROMPT,data(chapter,engine.source_rows(ranges)),engine.ANALYSIS_SCHEMA)


def test_wiki_short_references_and_initial_page_schema_share_actual_budget(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS=65536
    cfg=replace(config(),max_input_chars=6500)
    base={'destination':{'title':'Synthetic'},'source_revision':'fixture','assertions':[]}
    assertions=[{'id':str(i)*64,'text':'完整合成陈述。'*220} for i in range(1,5)]
    original=deepcopy((base,assertions,wiki_schema()))
    packets=list(wiki_inputs(base,assertions,[],cfg))
    assert [a['id'] for p in packets for a in p['assertions']]==[a['id'] for a in assertions]
    assert len(packets)>1
    for packet in packets:
        _,prepared,schema,_,initial=prepare_call(cfg,6,WIKI_PROMPT,packet,wiki_schema())
        assert initial and schema['properties']['patches']['minItems']==1
        assert [a['id'] for a in prepared['assertions']]==['a'+str(i+1) for i in range(len(prepared['assertions']))]
        assert_actual_call_fits(cfg,6,WIKI_PROMPT,packet,wiki_schema())
    assert (base,assertions,wiki_schema())==original

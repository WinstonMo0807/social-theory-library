"""Lossless stage-3 admission and real-client wire checks; no model/network calls."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from rest_framework.exceptions import ValidationError

from catalog import models as m
from catalog.services import intelligence as engine, knowledge_compilation_plan as plan
from catalog.services.intelligence_provider import prepare_call, fits_input, identity, SYSTEM, TASK
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIClient, AIResult, structured_messages
from tests.test_candidate_exact_compilation_budget import config
from tests.test_knowledge_core import source


def analysis(count=24, *, repeated=False):
    evidence = {"page_number":1, "start":0, "end":240, "exact":"有条件且存在反例。" * 30,
        "stance":"supports", "source_span_id":"s1", "extra":None}
    return {"summary":"完整合成输入，非业务结果", "questions":["谁在何种条件下主张？"],
        "methods":["材料解释"], "limitations":["不得概括为无条件结论"], "argument_role":"限定",
        "entities":[{"label":"甲", "kind":"concept", "definition":"本段定义", "context":"局部语境"}],
        "assertions":[{"text":f"主张{i}：" + "完整限定与反例。"*35, "predicate":"限定",
            "expression":"paraphrase", "subject":"甲", "object":"", "claimant":"甲",
            "participants":[{"role":"quoted", "label":"甲"}], "conditions":{"time":"研究对象时间"},
            "evidence":[deepcopy(evidence) if repeated else {**evidence, "start":i*240,
                "end":(i+1)*240, "source_span_id":f"s{i+1}"}]} for i in range(count)],
        "future_field":{"keep_null":None, "empty":[], "nested":{"note":"保留额外字段"}}}


def artifact(output, index=0):
    return SimpleNamespace(unit=f"window:{index}", output=output, output_hash=digest(output))


def packet(output):
    item = {"unit":"window:0", "source_artifact_hash":digest(output), "first_window":0,
        "window":0, "chapter":{"node_id":"chapter"}, "output":output}
    return plan._input([item], chapter=item["chapter"], plan=plan.SYNTHESIS_PLAN)


def test_dictionary_roundtrip_preserves_order_duplicates_stance_locators_and_unknown_fields():
    output = analysis(repeated=True)
    output['assertions'][1]['evidence'].append({**output['assertions'][0]['evidence'][0], 'stance':'opposes'})
    output['assertions'][2]['evidence'].append({**output['assertions'][0]['evidence'][0], 'page_number':2})
    output['assertions'][3]['evidence'].append({k:v for k,v in output['assertions'][0]['evidence'][0].items() if k!='extra'})
    original = packet(output); before = deepcopy(original)
    prepared = plan.prepare_synthesis_packet(original)
    assert prepared['source_transport'] == plan.SYNTHESIS_TRANSPORT
    assert len(prepared['evidence_table']) == 4
    assert plan.restore_synthesis_packet(prepared) == before == original
    assert len(json.dumps(prepared,ensure_ascii=False)) < len(json.dumps(original,ensure_ascii=False))
    tiny = packet({'summary':'', 'entities':[], 'assertions':[]})
    encoded = plan.prepare_synthesis_packet(tiny)
    assert encoded['source_transport'].endswith(':inline')
    assert plan.restore_synthesis_packet(encoded) == tiny


def test_fold_short_refs_round_trip_and_require_the_model_to_cover_every_source_in_order():
    sources = [dict(unit=f"chapter:{digest(i)}:{i}", output={"summary": str(i)}) for i in range(3)]
    data = plan._input(sources, previous_source_hash="", plan=plan.SYNTHESIS_PLAN)
    _, wire, schema, resolve, _ = prepare_call(config(), 3, plan.FOLD_PROMPT, data, plan.summary_schema())
    refs = ["u1", "u2", "u3"]
    assert wire["source_units"] == schema["properties"]["covered_units"]["items"]["enum"] == refs
    assert plan.restore_synthesis_packet(wire) == data
    assert resolve({"covered_units": refs, "summary": "x"}) == {"covered_units": data["source_units"], "summary": "x"}
    for invalid in [refs[:-1], refs[::-1], ["u1", "u2", "u2"], ["u1", "u2", "u4"]]:
        with pytest.raises(ValidationError):
            resolve({"covered_units": invalid})


def test_single_raw_window_in_a_fold_uses_the_same_short_reference_as_chapters():
    data = plan._input([{"unit":"window:895", "output":{"summary":"原文"}}],
                       previous_source_hash="prior", plan=plan.SYNTHESIS_PLAN)
    _, wire, _, resolve, _ = prepare_call(config(), 3, plan.FOLD_PROMPT, data, plan.summary_schema())
    assert wire["source_units"] == ["u1"]
    assert plan.restore_synthesis_packet(wire) == data
    assert resolve({"covered_units":["u1"]})["covered_units"] == ["window:895"]
    with pytest.raises(ValidationError):
        resolve({"covered_units":[]})


def test_incomplete_fold_retries_in_order_from_the_last_validated_summary(settings, monkeypatch):
    settings.INTELLIGENCE_EXECUTION = "local"
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    analyses = [artifact({"summary": f"s{i}", "entities": [], "assertions": []}, i) for i in range(3)]
    run = SimpleNamespace(execution_mode="provider", coverage={"window_groups": [{"node_id": i} for i in range(3)]})
    calls, accepted = [], []

    def model(run, stage, unit, data, prompt, schema, config, lease, validate):
        units = data["source_units"]
        calls.append(units)
        assert data["previous_source_hash"] == (accepted[-1].output_hash if accepted else "")
        output = {"summary": unit, "development": [], "limitations": [],
                  "covered_units": units[:1] if len(calls) == 1 else units}
        validate(output)
        saved = SimpleNamespace(output=output, output_hash=digest(output))
        accepted.append(saved)
        return saved

    monkeypatch.setattr(engine, "_model_artifact", model)
    result = plan.synthesize(run, analyses, config(), None)
    assert calls == [["window:0", "window:1", "window:2"], ["window:0"], ["window:1", "window:2"]]
    assert [u for a in accepted for u in a.output["covered_units"]] == [a.unit for a in analyses]
    assert result is accepted[-1]


def test_fragments_reconstruct_all_fields_and_each_actual_prepared_packet_fits(settings):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    cfg = replace(config(), max_input_chars=7000, max_output_tokens=8192,
        reasoning={**config().reasoning, 'compact_json':True})
    output = analysis(); before = deepcopy(output)
    batches = list(plan.chapter_batches([artifact(output)], [{'node_id':'chapter'}], cfg, lossless=True))
    sources = [s for b in batches for s in b['sources_in_order']]
    assert len(sources) > 1 and all('fragment' in s for s in sources)
    assert len({s['unit'] for s in sources}) == len(sources)
    assert plan.reconstruct_analysis_fragments(sources) == before == output
    for s in sources:
        if any(r['field']=='assertions' for r in s['output']['records']):
            assert s['entity_context'] == output['entities']
    for data in batches:
        prompt, prepared, schema, _, _ = prepare_call(cfg, 3, plan.CHAPTER_PROMPT, data, plan.summary_schema())
        assert plan.restore_synthesis_packet(prepared) == data
        messages = structured_messages(config=cfg, task=TASK, system_prompt=SYSTEM,
            document_text=prompt+'\n<source_data>'+json.dumps(prepared,ensure_ascii=False)+'</source_data>',
            schema=schema, strict=True)
        size = len(json.dumps({'messages':messages, 'schema':schema},ensure_ascii=False))
        assert fits_input(replace(cfg,max_input_chars=size), plan.CHAPTER_PROMPT,data,plan.summary_schema(),stage=3)
        assert not fits_input(replace(cfg,max_input_chars=size-1), plan.CHAPTER_PROMPT,data,plan.summary_schema(),stage=3)
    for broken in (sources[:-1], list(reversed(sources)), [sources[0], *sources]):
        with pytest.raises(ValidationError):
            plan.reconstruct_analysis_fragments(broken)
    broken = deepcopy(sources)
    broken[0]['output']['records'][0]['value'] = '改写'
    with pytest.raises(ValidationError, match='父产物'):
        plan.reconstruct_analysis_fragments(broken)


def test_atomic_oversize_and_corrupt_parent_fail_before_any_model(settings, monkeypatch):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    cfg = replace(config(), max_input_chars=7000)
    run = SimpleNamespace(execution_mode='provider', coverage={'window_groups':[{'node_id':'chapter'}]})
    monkeypatch.setattr(engine,'_model_artifact',lambda *a,**k:pytest.fail('No model for oversized atom'))
    output = analysis(1); output['future_field']['large'] = '不得裁剪😀'*2000
    before = deepcopy(output)
    with pytest.raises(ValidationError,match='blocked_requires_fragment'):
        plan.synthesize(run,[artifact(output)],cfg,None)
    assert output == before
    bad = artifact(analysis()); bad.output_hash = 'wrong'
    with pytest.raises(ValidationError,match='哈希'):
        list(plan.chapter_batches([bad],[{'node_id':'chapter'}],cfg,lossless=True))


@pytest.mark.django_db
def test_real_client_wire_and_cache_use_the_same_preparation(source,admin_user,settings,monkeypatch):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    settings.INTELLIGENCE_EXECUTION = 'local'
    cfg = config(); original_identity = identity(cfg)
    run = m.CurationRun.objects.create(work=source.asset.edition.work,edition=source.asset.edition,
        document_revision=source,created_by=admin_user,request_id=uuid4(),plan_version=2)
    data = packet(analysis(12,repeated=True)); original = deepcopy(data)
    prompt, prepared, schema, _, _ = prepare_call(cfg,3,plan.CHAPTER_PROMPT,data,plan.summary_schema())
    messages = structured_messages(config=cfg,task=TASK,system_prompt=SYSTEM,
        document_text=prompt+'\n<source_data>'+json.dumps(prepared,ensure_ascii=False)+'</source_data>',schema=schema,strict=True)
    expected, _ = AIClient(config=cfg)._request_payload(model=cfg.model,messages=messages,schema=schema,task=TASK)
    expected_wire = httpx.Request('POST','http://127.0.0.1',json=expected).content
    wires = []
    def respond(request):
        wires.append(request.content)
        output = {'summary':digest(json.loads(request.content)), 'development':[], 'limitations':[],
            'covered_units':data['source_units']}
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(output)}}],
            'usage':{'completion_tokens':5}})
    monkeypatch.setattr(AIClient,'_http_client',lambda self,**kw:httpx.Client(transport=httpx.MockTransport(respond)))
    def invoke():
        return engine._model_artifact(run,3,'chapter:fixture:0',data,plan.CHAPTER_PROMPT,plan.summary_schema(),cfg,None,
            validate=lambda output:plan.validate_synthesis(output,data))
    first = invoke()
    assert wires == [expected_wire] and first.input_manifest == original and data == original
    assert first.cache_key == engine._model_call_key(3,data,plan.CHAPTER_PROMPT,plan.summary_schema(),cfg,
        prepare_call(cfg,3,plan.CHAPTER_PROMPT,data,plan.summary_schema()))
    run._artifact_cache = {}; assert invoke().pk == first.pk and len(wires)==1
    changed_call = list(prepare_call(cfg,3,plan.CHAPTER_PROMPT,data,plan.summary_schema()))
    changed_call[1] = {**changed_call[1], 'source_transport':'future-version'}
    assert engine._model_call_key(3,data,plan.CHAPTER_PROMPT,plan.summary_schema(),cfg,changed_call) != first.cache_key
    data['sources_in_order'][0]['output']['assertions'][0]['conditions']['time']='新的完整条件'
    data['sources_in_order'][0]['source_artifact_hash']=digest(data['sources_in_order'][0]['output'])
    run._artifact_cache = {}; invoke(); assert len(wires)==2
    assert identity(cfg) == original_identity


@pytest.mark.django_db
def test_multiple_fragments_same_window_have_distinct_durable_units_and_resume(source,admin_user,settings,monkeypatch):
    settings.INTELLIGENCE_CONTEXT_TOKENS = 65536
    settings.INTELLIGENCE_EXECUTION = 'local'
    cfg = replace(config(),max_input_chars=7000)
    run = m.CurationRun.objects.create(work=source.asset.edition.work,edition=source.asset.edition,
        document_revision=source,created_by=admin_user,request_id=uuid4(),plan_version=2,
        coverage={'window_groups':[{'node_id':'chapter'}]})
    output = analysis(36); calls = []
    def model(cfg,prompt,text,schema):
        prepared = json.loads(text); original = plan.restore_synthesis_packet(prepared)
        assert original['plan']==plan.SYNTHESIS_PLAN
        structured_messages(config=cfg,task=TASK,system_prompt=SYSTEM,
            document_text=prompt+'\n<source_data>'+text+'</source_data>',schema=schema,strict=True)
        calls.append(original)
        result = {'summary':digest(original),'development':[],'limitations':['合成输出'],
            'covered_units':prepared['source_units']}
        return AIResult(result,cfg.provider,cfg.model,engine.PROMPT_VERSION,1,1,{})
    monkeypatch.setattr(engine,'map_analysis',model)
    summary = plan.synthesize(run,[artifact(output)],cfg,None)
    chapters = list(run.artifacts.filter(stage=3,unit__startswith='chapter:'))
    assert len(chapters)>1 and len({a.unit for a in chapters})==len(chapters)
    covered = [s for d in calls if 'chapter' in d for s in d['sources_in_order']]
    assert plan.reconstruct_analysis_fragments(covered)==output
    assert int(summary.unit.split(':')[-1]) == 0
    count = len(calls); run._artifact_cache = {}
    assert plan.synthesize(run,[artifact(output)],cfg,None).pk == summary.pk
    assert len(calls)==count
    with pytest.raises(ValidationError,match='覆盖'):
        plan.validate_synthesis({'covered_units':[]},calls[0])


@pytest.mark.parametrize('mode,execution',[('agent','local'),('provider','remote')])
def test_agent_remote_keep_original_stage3_packets(mode,execution,settings,monkeypatch):
    settings.INTELLIGENCE_EXECUTION=execution
    run=SimpleNamespace(execution_mode=mode,coverage={'window_groups':[{'node_id':'chapter'}]})
    output=analysis(1); calls=[]
    def capture(run,stage,unit,data,prompt,schema,cfg,lease,**kw):
        calls.append(data)
        result={'summary':'synthetic','development':[],'limitations':[], 'covered_units':data['source_units']}
        kw['validate'](result)
        return SimpleNamespace(unit=unit,output=result,output_hash=digest(result))
    monkeypatch.setattr(engine,'_model_artifact',capture)
    plan.synthesize(run,[artifact(output)],config(),None)
    assert len(calls)==1 and calls[0]['plan']=='ordered-chapters-v2'
    assert calls[0]['sources_in_order'][0]['output']==output
    assert 'source_transport' not in prepare_call(config(),3,plan.FOLD_PROMPT,calls[0],plan.summary_schema())[1]


@pytest.mark.parametrize('oversized_previous',[False,True])
def test_previous_plus_raw_window_summarizes_only_that_window_once(oversized_previous,settings,monkeypatch):
    settings.INTELLIGENCE_CONTEXT_TOKENS=65536
    settings.INTELLIGENCE_EXECUTION='local'
    cfg=replace(config(),max_input_chars=7000)
    groups=[{'node_id':'chapter-a'},{'node_id':'chapter-b'}]
    analyses=[artifact(analysis(3),0),artifact(analysis(3),1)]
    batches=list(plan.chapter_batches(analyses,groups,cfg,lossless=True))
    assert len(batches)==2 and all(len(d['sources_in_order'])==1 and
        'fragment' not in d['sources_in_order'][0] for d in batches)
    run=SimpleNamespace(execution_mode='provider',coverage={'window_groups':groups})
    calls=[]
    def model(run,stage,unit,data,prompt,schema,cfg,lease,**kw):
        assert fits_input(cfg,prompt,data,schema,stage=3)
        calls.append(data)
        if len(calls)==1:
            assert data['source_units']==['window:0']
            summary='前'*(9000 if oversized_previous else 3400)
        else:
            summary='独立完整章节的合成摘要'
        output={'summary':summary,'development':[],'limitations':[], 'covered_units':data['source_units']}
        kw['validate'](output)
        return SimpleNamespace(unit=unit,output=output,output_hash=digest(output))
    monkeypatch.setattr(engine,'_model_artifact',model)
    if oversized_previous:
        with pytest.raises(ValidationError,match='未截断'):
            plan.synthesize(run,analyses,cfg,None)
        assert len(calls)==1  # Previous alone is too large; no wasted chapter call.
    else:
        result=plan.synthesize(run,analyses,cfg,None)
        assert len(calls)==3
        assert calls[1]['source_units']==['window:1'] and 'previous' not in calls[1]
        assert calls[1]['sources_in_order'][0]['output']==analyses[1].output
        assert calls[2]['previous']=={'summary':'前'*3400,'development':[],'limitations':[]}
        assert calls[2]['source_units'][0].startswith('chapter:')
        assert result.unit.endswith(':1')


def test_truncated_chapter_keeps_each_complete_source_in_its_original_order(monkeypatch):
    from ingestion.services.ai_client import AIOutputLimit
    sources = [{"unit": f"window:{i}", "window": i, "output": {"summary": str(i)}} for i in range(4)]
    group = {"node_id": "chapter"}
    data = plan._input(sources, chapter=group, plan=plan.SYNTHESIS_PLAN)
    accepted = []
    def simulate(run, stage, unit, packet, prompt, schema, cfg, lease, validate):
        if len(packet["source_units"]) > 2:
            raise AIOutputLimit("truncated")
        accepted.extend(packet["sources_in_order"])
        result = {"covered_units":packet["source_units"], "summary":"summary", "development":[], "limitations":[]}
        validate(result)
        return SimpleNamespace(unit=unit, output_hash=digest(result), output=result)
    monkeypatch.setattr(engine, "_model_artifact", simulate)
    result = plan.summarize_chapter_batch(None, data, config(), None, lossless=True)
    assert accepted == sources
    assert [(s["first_window"], s["window"]) for s in result] == [(0, 1), (2, 3)]
    with pytest.raises(AIOutputLimit):
        plan.summarize_chapter_batch(None, data, config(), None, lossless=False)


def test_wiki_reads_every_assertion_after_incomplete_batch_without_reassigning_a_citation(monkeypatch):
    rows = [{"id":str(i), "text":str(i)} for i in range(3)]
    data = {"plan":"page-batches-v2", "assertions":rows, "existing_blocks":[], "omitted_context_blocks":["private"]}
    accepted = []
    def model(run, stage, unit, packet, prompt, schema, cfg, lease, validate):
        ids = [row["id"] for row in packet["assertions"]]
        assert packet["omitted_context_blocks"] == data["omitted_context_blocks"]
        output = {"covered_assertion_ids": ids[:1], "patches":[]}
        validate(output)
        accepted.extend(packet["assertions"])
        return SimpleNamespace(unit=unit, output=output)
    monkeypatch.setattr(engine, "_model_artifact", model)
    receipts = list(plan.read_wiki_packet(None, data, config(), None))
    assert accepted == rows
    assert [a.output["covered_assertion_ids"] for _, a in receipts] == [["0"],["1"],["2"]]
    assert len({unit for unit, _ in receipts}) == len(rows)


def test_new_work_wiki_revisits_uncited_claims_and_keeps_explained_no_change(monkeypatch):
    claims = [{"id": str(i)} for i in range(5)]
    packet = {"destination": {"identity": ["work", "w"]}, "assertions": claims,
              "existing_blocks": [], "omitted_context_blocks": []}
    def read(run, stage, unit, data, prompt, schema, cfg, lease, validate):
        ids = [row["id"] for row in data["assertions"]]
        patch = ({"operation": "none", "text": "", "reason": "这条材料不足以写入概述。", "assertion_ids": []}
                 if ids == ["4"] else {"operation": "add", "text": "测试段落", "reason": "见原句", "assertion_ids": ids[:1]})
        output = {"covered_assertion_ids": ids, "patches": [patch]}
        validate(output)
        return SimpleNamespace(output=output)
    monkeypatch.setattr(engine, "_model_artifact", read)
    decisions = [a.output for _, a in plan.read_wiki_packet(None, packet, config(), None)]
    assert [d["patches"][0]["assertion_ids"] for d in decisions] == [["0"], ["1"], ["2"], ["3"], []]
    assert decisions[-1]["covered_assertion_ids"] == ["4"]
    for scope in ({"omitted_context_blocks":["protected"]}, {"destination":{"identity":["entity","e"]}}):
        assert len(list(plan.read_wiki_packet(None, {**packet, **scope}, config(), None))) == 1

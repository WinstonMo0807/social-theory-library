"""Execution/coverage contracts, not a model-quality or hardware benchmark."""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from rest_framework.exceptions import ValidationError
from catalog import models as m
from catalog.services import intelligence as runner, knowledge_compilation_plan as plan
from catalog.services.intelligence_provider import fits_input, SYSTEM, TASK
from catalog.services.knowledge_compilation import run_configuration
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIInvalidOutput, AIResult, structured_messages
from tests.test_knowledge_core import source


def config():
    return run_configuration(SimpleNamespace(execution_mode="agent"))


def test_social_batch_resume_reuses_output_limit_only_for_the_same_packet(source, admin_user, monkeypatch):
    from ingestion.services.ai_client import AIOutputLimit
    run = m.CurationRun.objects.create(work=source.asset.edition.work, edition=source.asset.edition,
        document_revision=source, created_by=admin_user, request_id=uuid4(), plan_version=2)
    calls = []
    def exhaust(*args):
        calls.append(1)
        raise AIOutputLimit("达到输出上限", attempts=1)
    monkeypatch.setattr(runner, "map_analysis", exhaust)
    data = {"claims": [{"id": "c0"}, {"id": "c1"}]}
    cfg = config()
    for prompt in ("原指令", "原指令", "修订指令"):
        with pytest.raises(AIOutputLimit):
            runner._model_artifact(run, 5, "social-batch:test", data, prompt, {"type":"object"}, cfg, None)
    assert len(calls) == 2


@pytest.mark.django_db
@pytest.mark.parametrize('patches',[
    [], [{'operation':'none','text':'','reason':'','assertion_ids':[]}],
    [{'operation':'none','text':'不能藏入正文','reason':'测试','assertion_ids':[]}],
])
def test_native_initial_wiki_requires_an_explicit_honest_decision(source,admin_user,monkeypatch,patches):
    run=m.CurationRun.objects.create(work=source.asset.edition.work,edition=source.asset.edition,
        document_revision=source,created_by=admin_user,request_id=uuid4(),plan_version=2)
    cfg=config();cfg.reasoning={'evidence_mode':'source_span_ids_v2'}
    data={'assertions':[{'id':'fixture'}],'existing_blocks':[],'omitted_context_blocks':[]}
    def model(*args):
        return AIResult({'patches':patches,'covered_assertion_ids':['a1']},cfg.provider,cfg.model,runner.PROMPT_VERSION,1,1,{})
    monkeypatch.setattr(runner,'map_analysis',model)
    with pytest.raises(ValidationError):
        runner._model_artifact(run,6,'page:work:0',data,plan.WIKI_PROMPT,plan.wiki_schema(),cfg,None)
    assert run.artifacts.get(stage=6).status=='failed'
    assert not m.ChangeSet.objects.exists()


@pytest.mark.django_db
def test_native_initial_wiki_can_explain_no_change_without_fabricating_text(source,admin_user,monkeypatch):
    run=m.CurationRun.objects.create(work=source.asset.edition.work,edition=source.asset.edition,
        document_revision=source,created_by=admin_user,request_id=uuid4(),plan_version=2)
    cfg=config();cfg.reasoning={'evidence_mode':'source_span_ids_v2'}
    data={'assertions':[{'id':'fixture'}],'existing_blocks':[],'omitted_context_blocks':[]}
    def model(*args):
        return AIResult({'patches':[{'operation':'none','text':'','reason':'测试：缺少目标所需依据','assertion_ids':[]}],
            'covered_assertion_ids':['a1']},cfg.provider,cfg.model,runner.PROMPT_VERSION,1,1,{})
    monkeypatch.setattr(runner,'map_analysis',model)
    artifact=runner._model_artifact(run,6,'page:work:0',data,plan.WIKI_PROMPT,plan.wiki_schema(),cfg,None)
    assert artifact.output['patches'][0]['text']==''
    assert not m.ChangeSet.objects.exists()


@pytest.mark.django_db
def test_ordered_chapter_batches_preserve_all_windows_and_reuse_unaffected_chapters(source, admin_user, monkeypatch):
    run = m.CurationRun.objects.create(work=source.asset.edition.work, edition=source.asset.edition,
        document_revision=source, created_by=admin_user, request_id=uuid4(), plan_version=2,
        coverage={"window_groups":[{"node_id":str(i//3), "kind":"chapter", "title":"同名章"} for i in range(9)]})
    analyses = []
    for i in range(9):
        output = {"summary":f"论证{i}", "questions":[], "entities":[],
            "assertions":[{"text":f"限定{i}", "evidence":[{"stance":"opposes", "exact":f"原文{i}"}]}]}
        analyses.append(SimpleNamespace(unit=f"window:{i}", output=output, output_hash=digest(output)))
    calls = []
    def model(cfg, prompt, text, schema):
        data = json.loads(text)
        assert fits_input(cfg, prompt, data, schema)
        calls.append(data)
        output = {"summary":digest(data), "development":data["source_units"], "limitations":["fixture"],
            "covered_units":data["source_units"]}
        return AIResult(output, cfg.provider, cfg.model, runner.PROMPT_VERSION, 1, 1, {})
    monkeypatch.setattr(runner, "map_analysis", model)
    result = plan.synthesize(run, analyses, config(), None)
    assert result.unit == "fold:8" and len(calls) == 4  # 3 independent chapters + 1 ordered fold
    assert [s["unit"] for d in calls[:3] for s in d["sources_in_order"]] == [a.unit for a in analyses]
    assert [d["chapter"]["node_id"] for d in calls[:3]] == ["0", "1", "2"]
    assert all(s["output"] == analyses[s["window"]].output for d in calls[:3] for s in d["sources_in_order"])
    assert calls[-1]["source_units"] == ["chapter:0:2", "chapter:3:5", "chapter:6:8"]
    calls.clear(); run._artifact_cache = {}
    assert plan.synthesize(run, analyses, config(), None).pk == result.pk
    assert calls == []
    # A changed first chapter invalidates its own synthesis and the book fold,
    # never the independent later chapter products.
    analyses[0].output["summary"] = "修订后的论证"
    analyses[0].output_hash = digest(analyses[0].output)
    run._artifact_cache = {}
    updated = plan.synthesize(run, analyses, config(), None)
    assert len(calls) == 2 and calls[0]["chapter"]["node_id"] == "0"
    assert updated.output_hash != result.output_hash


def test_synthesis_rejects_missing_reordered_coverage_and_oversized_whole_output(monkeypatch):
    data = {"source_units":["window:0", "window:1"]}
    for units in (["window:0"], ["window:1", "window:0"], ["window:0", "window:0"]):
        with pytest.raises(ValidationError, match="覆盖"):
            plan.validate_synthesis({"covered_units":units}, data)
    run = SimpleNamespace(coverage={"window_groups":[{"node_id":"chapter"}]})
    output = {"summary":"超长😀"*20000}
    monkeypatch.setattr(runner, "_model_artifact", lambda *a, **k:pytest.fail("Oversized input reached model"))
    with pytest.raises(ValidationError, match="预算"):
        plan.synthesize(run, [SimpleNamespace(unit="window:0", output=output, output_hash=digest(output))], config(), None)


def test_wiki_packets_use_transport_budget_and_account_for_every_claim_and_block():
    cfg = config()
    cfg.max_input_chars = 9000
    base = {"destination":{"title":"作品"}, "assertions":[], "argument_context":{"summary":"全书限定"}}
    assertions = [{"id":str(i), "text":"支持、反对与适用条件😀"*100} for i in range(12)]
    contexts = [{"block":{"id":str(i), "type":"analysis", "text":"人工正文"*100}} for i in range(10)]
    packets = list(plan.wiki_inputs(base, assertions, contexts, cfg))
    assert len(packets) > 1
    assert [a for packet in packets for a in packet["assertions"]] == assertions
    for packet in packets:
        assert fits_input(cfg, plan.WIKI_PROMPT, packet, plan.wiki_schema())
        read = {c["block"]["id"] for c in packet["existing_blocks"]}
        omitted = set(packet["omitted_context_blocks"])
        assert not read & omitted and read | omitted == {str(i) for i in range(10)}
        plan.validate_wiki_batch({"patches":[], "covered_assertion_ids":[a["id"] for a in packet["assertions"]]}, packet)


def test_native_wiki_batches_cover_every_claim_without_exceeding_output_slots():
    cfg=config();cfg.reasoning={'evidence_mode':'source_span_ids_v2'}
    assertions=[{'id':str(i),'text':'完整测试陈述'} for i in range(19)]
    packets=list(plan.wiki_inputs({'destination':{'title':'测试页'}},assertions,[],cfg))
    assert [a for packet in packets for a in packet['assertions']]==assertions
    assert [len(p['assertions']) for p in packets]==[8,8,3]


@pytest.mark.django_db
def test_multiple_wiki_patches_share_one_call_and_keep_protection_and_source_dependencies(source, admin_user, monkeypatch):
    from catalog.services.editorial_revision import create_editorial_revision
    page = m.KnowledgePage.objects.create(work=source.asset.edition.work, slug="batch", title="作品")
    entity = m.Entity.objects.create(kind="concept", label="已有人工作品概念")
    block = {"id":str(uuid4()), "type":"analysis", "text":"人工正文", "origin":"human", "human_edited":True,
        "references":[{"type":"entity", "id":str(entity.pk)}]}
    create_editorial_revision(target_type="knowledge_page", target_id=page.pk, patch={"body_blocks":[block]},
        actor=admin_user, idempotency_key="batch-base")
    run = m.CurationRun.objects.create(work=source.asset.edition.work, edition=source.asset.edition,
        document_revision=source, created_by=admin_user, request_id=uuid4(), plan_version=2)
    assertions = [{"id":str(uuid4()), "kind":"assertion", "payload":{"text":f"有来源陈述{i}", "evidence":[]},
        "dependencies":[]} for i in range(4)]
    calls = []
    def model(run, stage, unit, data, *args, **kwargs):
        calls.append(data)
        refs = [a["id"] for a in data["assertions"]]
        output = {"covered_assertion_ids":refs, "patches":[
            {"operation":"add", "text":"相关论证集中说明", "reason":"新来源", "assertion_ids":refs[:2]},
            {"operation":"replace", "block_id":block["id"], "text":"新增限定", "reason":"相反证据", "assertion_ids":refs[2:]}]}
        kwargs["validate"](output)
        from catalog.services.intelligence_remote import validate_result
        validate_result(SimpleNamespace(stage=6, input_manifest=data), output)
        for invalid in ({**output, "covered_assertion_ids":refs[:1]},
                {**output, "patches":[output["patches"][1], output["patches"][1]]},
                {**output, "patches":[{**output["patches"][0], "assertion_ids":["foreign"]}]}):
            with pytest.raises(ValidationError):
                validate_result(SimpleNamespace(stage=6, input_manifest=data), invalid)
        return SimpleNamespace(pk=uuid4(), output=output)
    monkeypatch.setattr(runner, "_model_artifact", model)
    patches = runner.compile_wiki(run, assertions, config(), None)
    assert len(calls) == 1 and len(patches) == 2
    assert patches[1]["payload"]["human_protected"]
    from catalog.services.knowledge_core import page_content
    assert patches[1]["payload"]["base_hash"] == digest(page_content(page)[0][0])
    assert patches[0]["dependencies"] == sorted(a["id"] for a in assertions[:2])
    assert len({p["payload"]["block_id"] for p in patches}) == 2
    assert m.KnowledgePage.objects.get(pk=page.pk).body_blocks == []  # only suggestions, no canonical writes


def test_budget_matches_transport_including_unicode_schema_and_output(settings):
    cfg = config()
    data = {"text":"😀中文"*100}
    prompt, schema = "完整阅读", plan.summary_schema()
    assert fits_input(cfg, prompt, data, schema)
    settings.INTELLIGENCE_CONTEXT_TOKENS = cfg.max_output_tokens + 50
    assert not fits_input(cfg, prompt, data, schema)
    with pytest.raises(AIInvalidOutput):
        structured_messages(config=cfg, task=TASK, system_prompt=SYSTEM,
            document_text=prompt+"\n<source_data>"+json.dumps(data, ensure_ascii=False)+"</source_data>", schema=schema, strict=True)


@pytest.mark.django_db
def test_new_runs_pin_new_plan_and_old_runs_keep_legacy(source, admin_user, monkeypatch):
    monkeypatch.setattr(runner, "schedule", lambda run:None)
    old = m.CurationRun.objects.create(work=source.asset.edition.work, edition=source.asset.edition,
        document_revision=source, created_by=admin_user, request_id=uuid4())
    new = runner.create_run(source, admin_user, request_id=uuid4(), execution_mode="agent")
    old.refresh_from_db()
    assert old.plan_version == 1 and new.plan_version == 2
    assert runner.create_run(source, admin_user, request_id=new.request_id, execution_mode="agent").pk == new.pk

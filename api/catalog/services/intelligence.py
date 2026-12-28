"""Eight-stage curation over immutable source windows and durable artifacts."""
import json
import re
import time
from uuid import uuid4, uuid5
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from catalog import models as m
from ingestion.services.ai_client import AIInvalidOutput
from catalog.services.knowledge_sources import current_structure, digest, require_revision_access
from catalog.services.knowledge_core import require_editor, match_entities, page_content, page_metadata
from catalog.services.intelligence_provider import configuration, identity, map_analysis, prepare_call, fits_input, PROMPT_VERSION
from catalog.services.intelligence_source_context import CONTEXT_PROTOCOLS, PROTOCOL as SOURCE_CONTEXT
from catalog.services.intelligence_sentence_reading import VOICE_PROTOCOL
from catalog.services.intelligence_changes import submit_draft, uuid_value, proposal_fingerprint
from common.task_runtime import (
    queue_or_wait,
    register_executor_heartbeat,
    renew_demand_lease,
    configured_executor_kind,
)

STAGES = ["文献读取", "章节分析", "全书综合", "实体匹配", "学术陈述", "知识页编纂", "变更集", "管理员审核"]
SOURCE_SELECTION_VERSION = "leaf-ranges-v3-output-safe"
# Keep stage-2 source packets small enough for the bounded native JSON response
# budget. The full source remains covered by adjacent windows and immutable
# page offsets, so this is a planning limit rather than truncation.
# A conservative source budget keeps the structured response below the native
# decoder ceiling. A later adaptive split handles unusually dense passages.
ANALYSIS_SOURCE_OUTPUT_SAFE_CHARS = 320
ANALYSIS_PROMPT = (
    "按文献顺序分析全部输入段落。引文偏移采用各段给定的原始页面起点，Unicode code point，结束不含。列出研究问题、概念、方法及有直接证据的陈述。"
    "主张者不等于书籍作者；额外参与者在participants标明quoted/criticized等角色，并在entities逐一列出。conditions只填写原文支持的时间、地区、人群、研究对象和概念用法，未知留空。")
STRING = {"type": "string"}
ENTITY_SCHEMA = {"type": "object", "required": ["label", "kind", "definition", "context"], "properties": {
    "label": STRING, "kind": {"type":"string", "enum": list(m.Entity.Kind.values)}, "definition": STRING, "context": STRING}}
EVIDENCE_SCHEMA = {"type": "object", "required": ["page_number", "start", "end", "exact", "stance"], "properties": {
    "page_number": {"type":"integer"}, "start": {"type":"integer"}, "end": {"type":"integer"}, "exact": STRING,
    "stance": {"type":"string", "enum":["supports","opposes","qualifies","context"]}}}
ASSERTION_SCHEMA = {"type":"object", "required":["text","predicate","expression","claimant","subject","object","evidence"], "properties": {
    **{k:STRING for k in ["text","predicate","expression","claimant","subject","object"]},
    "expression":{"type":"string","enum":["author_claim","direct_quote","paraphrase","criticized_claim","editorial_judgment"]},
    "category":STRING, "direction":{"type":"string","enum":["directed","undirected"]},
    "conditions":{"type":"object","properties":{k:STRING for k in ["time","region","population","research_object","concept_usage","other"]}},
    "participants":{"type":"array","items":{"type":"object","required":["role","label"],"properties":{
        "role":{"type":"string","enum":["subject","object","claimant","quoted","criticized","context"]},"label":STRING}}},
    "evidence":{"type":"array","items":EVIDENCE_SCHEMA}}}
ANALYSIS_SCHEMA = {"type":"object", "required":["summary","questions","entities","assertions"], "properties": {
    "summary": STRING, "questions":{"type":"array","items":STRING},
    "methods":{"type":"array","items":STRING}, "limitations":{"type":"array","items":STRING},
    "argument_role":STRING,
    "entities":{"type":"array","items":ENTITY_SCHEMA}, "assertions":{"type":"array","items":ASSERTION_SCHEMA}}}
STRUCTURE_LEAK_PATTERN = re.compile(r"(?:\"(?:summary|questions|methods|limitations|entities|assertions)\"|(?:summary|questions|methods|limitations|entities|assertions))\s*:")
SUMMARY_SCHEMA = {"type":"object", "required":["summary","development","limitations"],
    "properties": {"summary":STRING,"development":{"type":"array","items":STRING},"limitations":{"type":"array","items":STRING}}}
MATCH_SCHEMA = {"type": "object", "required": ["comparisons"], "properties": {"comparisons": {"type": "array", "items": {
    "type": "object", "required": ["candidate_id", "judgment", "reason"], "properties": {
        "candidate_id": STRING, "judgment": {"type": "string", "enum": ["same_suggested", "different", "uncertain"]}, "reason": STRING}}}}}
WIKI_SCHEMA = {"type":"object", "required":["text","reason","assertion_ids"], "properties": {
    "operation":{"type":"string","enum":["add","replace","delete","none"]},"block_id":STRING,
    "text":STRING,"reason":STRING,"assertion_ids":{"type":"array","items":STRING}}}


def validate_wiki_patch(output, data):
    operation=output.get("operation","add")
    refs=output.get("assertion_ids",[])
    changed=operation in {"replace","delete"} or bool(output.get("text","").strip())
    if operation not in {"add","replace","delete","none"} or set(refs)-{a["id"] for a in data["assertions"]} or (changed and not refs):
        raise ValidationError("知识页建议缺少本批原文陈述来源，或操作类型无效。")
    if operation in {"replace","delete"}:
        blocks=[c for c in data["existing_blocks"] if c["block"]["id"]==output.get("block_id")]
        if len(blocks)!=1 or blocks[0]["block"].get("type") not in {"analysis","paragraph","heading"}:
            raise ValidationError("修改目标必须是本次实际读取的唯一文字区块。")
        if not output.get("reason","").strip() or operation=="replace" and not output.get("text","").strip():
            raise ValidationError("区块修改须说明理由并填写替换正文。")


def is_whole_book_scope(scope, page_count):
    start, end = scope.get("start", 1), scope.get("end", page_count)
    return (scope.get("mode") == "whole" and type(start) is int and type(end) is int
            and start == 1 and end == page_count)



FULL_CLAIM_REVIEW = "evidence_recheck_full_v4"
RECHECK_READINGS = {"evidence_recheck_v1", "evidence_recheck_keyed_v2", "evidence_recheck_roles_v3", FULL_CLAIM_REVIEW}
MODALITY_READINGS = {"evidence_check_v4_qualifiers", FULL_CLAIM_REVIEW}
COMPARISON_READINGS = {"evidence_check_v4_comparisons", *MODALITY_READINGS}
AUDITED_READINGS = {"evidence_check_v4_audited", *RECHECK_READINGS, *COMPARISON_READINGS}
FOCUSED_READINGS = {"evidence_check_v3", "evidence_check_v4", *AUDITED_READINGS}



def validate_scope(revision, scope=None):
    scope = scope or {"mode": "whole"}
    if not isinstance(scope, dict) or scope.get("mode") not in {"whole", "pages"}:
        raise ValidationError("请明确选择整部文献或PDF页范围。")
    if scope["mode"] == "pages" and (type(scope.get("start")) is not int or type(scope.get("end")) is not int or not 1 <= scope["start"] <= scope["end"] <= revision.asset.page_count):
        raise ValidationError("分析页范围不在此版本内。")
    if scope["mode"] == "whole" and not is_whole_book_scope(scope, revision.asset.page_count):
        raise ValidationError("整书任务须覆盖本版本全部 PDF 页；局部处理请选择页范围。")
    if "claim_reading" in scope and scope["claim_reading"] not in FOCUSED_READINGS | {VOICE_PROTOCOL, *CONTEXT_PROTOCOLS}:
        raise ValidationError("指定的候选主张核对协议无效。")
    if "claim_review_profile" in scope and (scope.get("claim_reading") != SOURCE_CONTEXT
            or not isinstance(scope["claim_review_profile"], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", scope["claim_review_profile"])):
        raise ValidationError("本机复读模型须使用已登记的配置名。")
    for option in ("complete_source_lists", "resolve_print_dates", "catalog_fields"):
        if option in scope and (type(scope[option]) is not bool or scope.get("claim_reading") != SOURCE_CONTEXT):
            raise ValidationError("这些选项需要使用带上下文的逐句阅读。")
    if "wiki_target_batches" in scope:
        raise ValidationError("自动关联的知识页须由编纂订阅计算。")
    targets = scope.get("target_page_ids", [])
    if not isinstance(targets, list) or len(targets) > 30:
        raise ValidationError("编纂目标知识页最多30项。")
    for key in targets:
        uuid_value(key)
    if scope.get("compilation_id"):
        uuid_value(scope["compilation_id"])
    return scope


@transaction.atomic
def create_run(revision, actor, *, request_id, scope=None, profile_key="", execution_mode="provider",
               wiki_target_batches=None):
    require_editor(actor)
    require_revision_access(revision, actor, editorial=True)
    scope = validate_scope(revision, scope)
    if wiki_target_batches is not None:
        if not scope.get("compilation_id"):
            raise ValidationError("自动分批须绑定有效订阅。")
        scope = {**scope, "wiki_target_batches":wiki_target_batches}
    if execution_mode not in {"provider", "agent"}:
        raise ValidationError("编纂执行方式无效。")
    fingerprint = digest([str(revision.pk), scope, profile_key])
    if execution_mode == "agent":
        fingerprint = digest([fingerprint, "interactive-agent"])
    old = m.CurationRun.objects.filter(request_id=uuid_value(request_id)).first()
    if old:
        if old.input_hash != fingerprint or old.created_by_id != actor.pk:
            raise ValidationError("请求ID已用于不同任务。")
        return old
    config = configuration(profile_key)
    run = m.CurationRun.objects.create(work=revision.asset.edition.work, edition=revision.asset.edition,
        document_revision=revision, scope=scope, created_by=actor, request_id=request_id, input_hash=fingerprint,
        profile_key=config.profile_key, execution_mode=execution_mode, plan_version=2, model_identity=identity(config),
        status="waiting" if config.enabled or execution_mode == "agent" else "waiting_configuration")
    if execution_mode == "agent":
        from catalog.services.knowledge_compilation import run_configuration
        run.model_identity = identity(run_configuration(run))
        run.save(update_fields=["model_identity", "updated_at"])
    schedule(run)
    return run


def schedule(run):
    result = queue_or_wait(owner_type="curation_run", owner_key=str(run.pk), capability="llm_large",
        idempotency_key=f"curation:{run.pk}:{run.version}", payload={"task_kind":"curation_run", "run_id":str(run.pk), "version":run.version},
        preferred_queue="intelligence", publication_blocking=False)
    run.demand = result.demand
    run.save(update_fields=["demand", "updated_at"])
    # One queue message containing references only. A worker can prepare sources
    # before the user configures a model, then leave a truthful waiting state.
    from catalog.intelligence_tasks import execute_curation
    def dispatch():
        try:
            execute_curation.apply_async(args=[str(run.pk), run.version], queue="intelligence")
        except Exception:
            m.CurationRun.objects.filter(pk=run.pk,version=run.version).update(status="waiting_executor",
                error={"code":"queue_unavailable","message":"执行队列未连接，任务和范围已保存，可恢复。"})
    transaction.on_commit(dispatch)


@transaction.atomic
def control_run(run_id, actor, action):
    require_editor(actor)
    from django.db.models import Q
    # Remote completion locks demand before run; use the same order here.
    initial = m.CurationRun.objects.get(pk=run_id)
    demands = list(m.CapabilityDemand.objects.select_for_update().filter(
        Q(pk=initial.demand_id) | Q(payload__run_id=str(run_id))).order_by("pk"))
    run = m.CurationRun.objects.select_for_update().get(pk=run_id)
    require_revision_access(run.document_revision, actor, editorial=True)
    if action == "cancel":
        from common.task_runtime import _release_executor_load
        for demand in demands:
            if demand.state in {"completed","canceled"}:
                continue
            if demand.state == "claimed":
                _release_executor_load(demand)
            demand.state, demand.claimed_by, demand.lease_token, demand.lease_expires_at = "canceled", None, None, None
            demand.save()
        run.status, run.finished_at = "canceled", timezone.now()
        run.version += 1
        run.save()
    elif action == "resume":
        if run.status in {"running", "waiting", "succeeded", "empty", "partial"}:
            return run
        from common.task_runtime import _release_executor_load
        for demand in demands:
            if demand.state in {"completed","canceled"}:
                continue
            if demand.state == "claimed": _release_executor_load(demand)
            demand.state="canceled";demand.claimed_by=None;demand.lease_token=None;demand.lease_expires_at=None;demand.save()
        run.version += 1
        run.status, run.error, run.finished_at = "waiting", {}, None
        run.save()
        schedule(run)
    else:
        raise ValidationError("不支持的任务操作。")
    return run


def _guard(run, lease=None, *, lock=False):
    # Cancellation and remote completion also lock the demand before the run.
    runs = m.CurationRun.objects.all()
    demands = m.CapabilityDemand.objects.select_related("claimed_by")
    if lock:
        demands = demands.select_for_update(of=("self",))
        runs = runs.select_for_update()
    demand = demands.get(pk=lease.demand_id) if lease else None
    current = runs.get(pk=run.pk)
    if current.version != run.version or current.status == "canceled":
        raise ValidationError("任务已取消或恢复，旧执行结果不再写回。")
    require_editor(current.created_by)
    require_revision_access(current.document_revision, current.created_by, editorial=True)
    if current.scope.get("compilation_id"):
        from catalog.services.knowledge_workspace import _unavailable_revisions
        if (not m.KnowledgeCompilation.objects.filter(
                pk=current.scope["compilation_id"], enabled=True, latest_run=current).exists()
                or _unavailable_revisions(m.DocumentRevision.objects.filter(pk=current.document_revision_id)).exists()):
            raise ValidationError("持续编纂已暂停或来源已更新，旧结果不再写回。")
    if lease:
        if (current.demand_id != demand.pk or demand.state != "claimed"
                or demand.claimed_by is None or demand.claimed_by.executor_id != lease.executor_id
                or demand.lease_token != lease.lease_token or demand.lease_expires_at is None
                or demand.lease_expires_at <= timezone.now()):
            raise ValidationError("执行租约已失效，旧结果不再写回。")
    return current


@transaction.atomic
def _update_progress(run, lease, **fields):
    _guard(run, lease, lock=True)
    m.CurationRun.objects.filter(pk=run.pk).update(**fields)


def _save_artifact(run, stage, unit, data, output, *, config=None, result=None, lease=None, elapsed=0, cache_key=None, reused_from=None, model_passes=()):
    from catalog.services.intelligence_provider import artifact_version
    version = artifact_version(stage, unit)
    model = identity(config) if config else {}
    key = cache_key or digest([PROMPT_VERSION, stage, data, model])
    output_hash = digest(output)
    no_candidates = stage == 2 and unit.startswith("window:") and not output.get("entities") and not output.get("assertions")
    status = "empty" if not output or no_candidates else "succeeded"
    with transaction.atomic():
        _guard(run, lease, lock=True)
        if result is None and reused_from is None:
            # Resuming a Wiki window rebuilds the same entity/assertion packets.
            # Keep their durable receipts instead of rewriting whole-book JSON
            # and briefly moving the visible stage back to entity matching.
            existing = m.CurationArtifact.objects.filter(run=run, stage=stage, unit=unit,
                cache_key=key, output_hash=output_hash, status=status,
                schema_version=version).defer("input_manifest").first()
            if existing:
                return existing
        usage = {"model_calls":result.attempts, "tokens":result.usage, "cost":None} if result else {"model_calls":0}
        if len(model_passes) > 1:
            usage.update(model_calls=sum(call["attempts"] for call in model_passes), passes=model_passes)
        if reused_from:
            usage.update(reused_from_artifact_id=str(reused_from.pk), reused_output_hash=reused_from.output_hash)
        artifact, _ = m.CurationArtifact.objects.update_or_create(run=run, stage=stage, unit=unit, defaults={
            "cache_key":key, "schema_version":version, "status":status,
            "input_manifest": data, "output":output, "output_hash":output_hash, "model_identity":model,
            "usage": usage,
            "elapsed_ms":elapsed, "executor_id":lease.executor_id if lease else "", "error":{}})
        m.CurationRun.objects.filter(pk=run.pk, version=run.version).update(stage=stage, updated_at=timezone.now())
    return artifact


def _execution_protocol(run):
    from django.conf import settings
    if run.execution_mode == "agent":
        return "agent_original_payload_v1"
    if settings.INTELLIGENCE_EXECUTION == "remote":
        return "remote_original_payload_v1"
    return "provider_local_prepared_v1"


def _model_call_key(stage, data, prompt, schema, config, call, *, version=PROMPT_VERSION,
                    execution_protocol="provider_local_prepared_v1"):
    if call:
        # Bind the generated schema, including each window's source-ID enum.
        prompt, schema = call[0], call[2]
        if stage in {2, 3}:
            data = call[1]
    # A new revision may retain an identical window. Its exact ranges and book
    # identity must match before reusing interpretation; revalidate every quote.
    cache_data = {k:v for k,v in data.items() if k != "revision"} if stage == 2 else data
    resolver_version = ""
    if stage == 2 and (config.reasoning or {}).get('evidence_mode') == 'source_span_ids_v2':
        from catalog.services.intelligence_source_spans import RESOLVER_VERSION
        resolver_version = RESOLVER_VERSION
    key_parts = [version, stage, cache_data, prompt, schema, identity(config), execution_protocol]
    if resolver_version:key_parts.append(resolver_version)
    return digest(key_parts)


def _model_artifact(run, stage, unit, data, prompt, schema, config, lease, validate=None):
    from catalog.services.intelligence_provider import artifact_version
    version = artifact_version(stage, unit)
    execution_protocol = _execution_protocol(run)
    repair_call = stage == 2 and unit.startswith(("claim-fix:", "sentence-roles:", "catalog-fields:"))
    prepare_native = stage == 2 and not repair_call and execution_protocol == "provider_local_prepared_v1"
    from catalog.services.knowledge_compilation_plan import SYNTHESIS_PLAN
    prepare_synthesis = (stage == 3 and execution_protocol == "provider_local_prepared_v1"
        and data.get("plan") == SYNTHESIS_PLAN)
    call = prepare_call(config, stage, prompt, data, schema) if stage == 6 or prepare_native or prepare_synthesis else None
    if repair_call:
        call = prepare_call(config, None, prompt, data, schema)
    key = _model_call_key(stage, data, prompt, schema, config, call, version=version,
        execution_protocol=execution_protocol)
    if call and stage == 6:
        prompt, schema = call[0], call[2]
    # A resume walks the earlier outputs to reconstruct the ordered fold. Read
    # each stage's completed receipts once, without reloading their source text
    # or rewriting a receipt just because another run has the same cache key.
    stages = getattr(run, "_artifact_cache", None)
    if stages is None:
        stages = run._artifact_cache = {}
    if stage not in stages:
        stages[stage] = {a.unit:a for a in run.artifacts.filter(stage=stage, status__in=["succeeded","empty"])
            .only("id", "run_id", "stage", "unit", "cache_key", "status", "output", "output_hash")}
    own = stages[stage].get(unit)
    legacy_match = False
    if stage == 2 and prepare_native and own and own.cache_key != key:
        legacy_call = prepare_call(config, stage, prompt, data, schema, compact_wire=False)
        legacy_key = _model_call_key(stage, data, prompt, schema, config, legacy_call,
                                     version=version, execution_protocol=execution_protocol)
        legacy_match = own.cache_key in {legacy_key, digest([legacy_key, "analysis-validator-repair-v1"])}
    if prepare_synthesis and call[1].get("unit_reference_protocol") and own and own.cache_key != key:
        legacy_call = prepare_call(config, stage, prompt, data, schema, compact_wire=False)
        legacy_match = own.cache_key == _model_call_key(stage, data, prompt, schema, config, legacy_call,
            version=version, execution_protocol=execution_protocol)
    if (prepare_native and stage == 2 and run.plan_version == 2 and unit.startswith("window:")
            and (not own or not (own.cache_key == key or legacy_match))):
        from catalog.services.intelligence_adaptive import decoder_config
        config = decoder_config(config, data["ranges"])
        key = _model_call_key(stage, data, prompt, schema, config, call, version=version,
                              execution_protocol=execution_protocol)
    cached = own if own and (own.cache_key == key or legacy_match) else m.CurationArtifact.objects.filter(
        cache_key=key, status__in=["succeeded","empty"]).order_by("created_at", "id").first()
    if cached:
        if cached.output_hash != digest(cached.output):
            raise ValidationError("已保存产物哈希不符。")
        if validate:
            try:
                validate(cached.output)
            except ValidationError as exc:
                if stage != 2:
                    raise
                # A stricter stage-two validator may invalidate an older
                # receipt. Archive the exact old payload before re-running it
                # under a new cache identity, preserving source and output
                # evidence for audit.
                archive_unit = f"{cached.unit}:superseded:{(cached.output_hash or digest(cached.output))[:12]}"
                m.CurationArtifact.objects.get_or_create(
                    run=cached.run,
                    stage=cached.stage,
                    unit=archive_unit[:160],
                    defaults={
                        "cache_key": cached.cache_key,
                        "schema_version": cached.schema_version,
                        "status": "superseded",
                        "input_manifest": cached.input_manifest,
                        "execution_request": cached.execution_request,
                        "output": cached.output,
                        "output_hash": cached.output_hash,
                        "usage": cached.usage,
                        "elapsed_ms": cached.elapsed_ms,
                        "model_identity": cached.model_identity,
                        "executor_id": cached.executor_id,
                        "error": {"code": "invalid_under_current_validator", "message": str(exc)[:1200]},
                    },
                )
                cached = None
        if cached and cached.run_id == run.pk and cached.unit == unit:
            return cached
        if cached:
            saved = _save_artifact(run, stage, unit, data, cached.output, config=config, lease=lease, cache_key=key, reused_from=cached)
            stages[stage][unit] = saved
            return saved
    _guard(run, lease)
    if run.execution_mode == "agent":
        from catalog.services.knowledge_compilation import queue_agent_stage
        queue_agent_stage(run, stage, unit, data, prompt, schema, config, key, lease)
    from django.conf import settings
    if settings.INTELLIGENCE_EXECUTION == "remote":
        from catalog.services.intelligence_remote import queue_stage
        queue_stage(run,stage,unit,data,prompt,schema,config,key,lease)
    if lease:
        lease_seconds = max(int(config.timeout) + 180, 900)
        register_executor_heartbeat(
            executor_id=lease.executor_id,
            capabilities=["llm_large", "document_parse"],
            kind=configured_executor_kind(),
            concurrency=1,
            ttl_seconds=lease_seconds,
            metadata={"task_kinds": ["curation_run"], "task_profile": config.profile_key},
        )
        renew_demand_lease(
            lease.demand_id,
            lease.lease_token,
            executor_id=lease.executor_id,
            lease_seconds=lease_seconds,
        )
    if prepare_synthesis and unit.startswith(("fold:", "chapter:")) and len(data["source_units"]) > 1:
        from catalog.services.knowledge_compilation_plan import INCOMPLETE_SYNTHESIS, SynthesisCoverageError
        # A previously rejected batch with the very same wire/model/cache identity
        # can go straight to the ordered-prefix retry. Keep its raw receipt intact.
        rejected = run.artifacts.filter(stage=3, unit=unit, cache_key=key, status="failed",
            error__code__in=["AIOutputLimit", "SynthesisCoverageError", "ValidationError"]).values("error", "input_manifest").first()
        if rejected and rejected["input_manifest"] == data and rejected["error"]["code"] == "AIOutputLimit":
            from ingestion.services.ai_client import AIOutputLimit
            raise AIOutputLimit(rejected["error"]["message"])
        if (rejected and rejected["input_manifest"] == data
                and INCOMPLETE_SYNTHESIS in rejected["error"].get("message", "")):
            raise SynthesisCoverageError(INCOMPLETE_SYNTHESIS)
    if stage == 6 and unit.startswith("page:") and data.get("plan") == "page-batches-v2" and len(data["assertions"]) > 1:
        from .knowledge_compilation_plan import WIKI_COVERAGE_ERROR, WikiCoverageError
        rejected = run.artifacts.filter(stage=stage, unit=unit, cache_key=key, status="failed",
            error__code__in=["AIOutputLimit", "ValidationError", "WikiCoverageError"]).values("error","input_manifest").first()
        if rejected and rejected["input_manifest"] == data:
            if rejected["error"]["code"] == "AIOutputLimit":
                from ingestion.services.ai_client import AIOutputLimit
                raise AIOutputLimit(rejected["error"]["message"])
            if WIKI_COVERAGE_ERROR in rejected["error"].get("message",""):
                raise WikiCoverageError(WIKI_COVERAGE_ERROR)
    if stage == 2 and run.plan_version == 2 and unit.startswith("window:"):
        from catalog.services.intelligence_source_spans import missing_batch_evidence
        previous = run.artifacts.filter(stage=stage, unit=unit, cache_key=key, status="failed",
            error__code="ValidationError", input_manifest=data).values("output", "error").first()
        if (previous and "缺少原文句段编号" in previous["error"].get("message", "")
                and missing_batch_evidence(previous["output"])):
            raise ValidationError("模型陈述缺少原文句段编号。")
    if (stage == 2 and unit.startswith("catalog-fields:") or stage == 5 and (
            unit.startswith(("claim-check:", "claim-voice:", "claim-recheck:"))
            or unit.startswith("social-batch:") and len(data.get("claims", [])) > 1)):
        from ingestion.services.ai_client import AIOutputLimit
        if run.artifacts.filter(stage=stage, unit=unit, cache_key=key, status="failed",
                error__code="AIOutputLimit", input_manifest=data).exists():
            # The caller can split this identical request and preserve the
            # existing failure. A different model, budget, or schema gets a new key.
            raise AIOutputLimit("原批次在相同模型和预算下达到输出上限，复用回执并继续分组。")
    started = time.monotonic()
    unvalidated = None
    model_passes = []
    try:
        call_prompt, call_data, call_schema, resolve_output, native_initial_page = call or prepare_call(config, stage, prompt, data, schema)
        semantic_repair = False
        while True:
            result = map_analysis(config, call_prompt, json.dumps(call_data, ensure_ascii=False), call_schema)
            model_passes.append({"attempts": result.attempts, "tokens": result.usage,
                                 "prompt_schema_sha256": digest([call_prompt, call_schema])})
            unvalidated = result.data
            try:
                if resolve_output:
                    from dataclasses import replace
                    result = replace(result, data=resolve_output(result.data))
                if native_initial_page:
                    patches=result.data.get('patches')
                    if not isinstance(patches,list) or not patches:
                        raise ValidationError('新知识页缺少编纂决定，未把空产物记为有效草稿。')
                    for patch in patches:
                        if patch.get('operation')=='none' and (not patch.get('reason','').strip()
                                or patch.get('text','').strip() or patch.get('assertion_ids')):
                            raise ValidationError('未提出知识页草稿时须说明具体原因，且不能附带正文或伪装引用。')
                if validate:
                    validate(result.data)
                break
            except ValidationError as exc:
                if stage != 2 or semantic_repair:
                    if stage == 2 and semantic_repair and "学术陈述正文与谓词必须非空" in str(exc):
                        # A malformed empty claim has no publishable meaning.
                        # Quarantine only that item, preserve every valid claim
                        # and its exact source anchors, then re-run the normal
                        # validator before saving the artifact.
                        from dataclasses import replace
                        from catalog.services.intelligence_source_spans import drop_empty_claims
                        repaired_raw, dropped = drop_empty_claims(result.data)
                        if dropped:
                            try:
                                repaired = replace(result, data=resolve_output(repaired_raw) if resolve_output else repaired_raw)
                                if validate:
                                    validate(repaired.data)
                            except ValidationError:
                                pass
                            else:
                                repaired.data.setdefault("source_span_resolution", {})["empty_claims_quarantined"] = dropped
                                result = repaired
                                break
                    if (stage == 2 and semantic_repair and resolve_output
                            and "未声明的实体编号" in str(exc)):
                        from dataclasses import replace
                        repaired = replace(result, data=resolve_output(result.data, allow_unresolved=True))
                        if validate:
                            validate(repaired.data)
                        result = repaired
                        break
                    raise
                semantic_repair = True
                if unit.startswith("window:"):
                    from catalog.services.intelligence_source_spans import retry_claim_schema
                    call_schema = retry_claim_schema(call_schema)
                    call_prompt += (
                        " 每项陈述须用非空正文写出原文支持的命题，并用非空谓词交代关系。"
                        "保留陈述者、限定及证据；原文不支持完整命题时，在 limitations（lim）说明缺口。"
                    )
                if resolve_output and "句段编号" in str(exc):
                    from catalog.services.intelligence_source_spans import retry_evidence_schema, EVIDENCE_RETRY_PROMPT
                    call_schema = retry_evidence_schema(call_schema)
                    call_prompt += EVIDENCE_RETRY_PROMPT
                if unit.startswith("window:") or (resolve_output and "句段编号" in str(exc)):
                    model_passes[-1]["rejected_output"] = unvalidated
                    model_passes[-1]["rejected_sha256"] = digest(unvalidated)
                call_prompt += (
                    " 上一轮结构化结果未通过来源关系校验。请基于同一份 source_spans 和给定 schema 重新完整输出。"
                    "实体 ref 只能来自本次返回的 entities，关系 ref 不明确时填写空字符串，不得引用未声明编号。"
                    "失败原因：" + str(exc)[:240]
                )
                if stage == 2 and "结构化字段泄漏" in str(exc):
                    call_prompt += (
                        " summary、argument_role 和 limitations 等文本字段只能写自然语言。"
                        "不要在任何文本字段中输出 JSON 对象、数组或字段名加冒号的结构片段。"
                        "questions、methods、entities、assertions 等字段只能出现在顶层 JSON 对象的对应字段中。"
                    )
    except Exception as exc:
        with transaction.atomic():
            _guard(run, lease, lock=True)
            m.CurationArtifact.objects.update_or_create(run=run, stage=stage, unit=unit, defaults={
                "cache_key": key, "schema_version": version, "status": "failed", "input_manifest": data,
                "output": unvalidated or {}, "output_hash": "", "model_identity": identity(config),
                "usage": {"model_calls": sum(call["attempts"] for call in model_passes) + exc.attempts if isinstance(getattr(exc, "attempts", None), int) else None,
                          "tokens": getattr(exc, "usage", None), "cost": None,
                          **({"prior_passes": model_passes} if model_passes else {})},
                "elapsed_ms": round((time.monotonic()-started)*1000),
                "error": {"code": type(exc).__name__, "message": str(exc)[:1200],
                          **({"provider_code": exc.code} if getattr(exc,"code",None) in {"resource_pressure","inference_busy"} else {}),
                          **({"partial_sha256": exc.partial_sha256} if getattr(exc, "partial_sha256", None) else {})}})
        raise
    saved = _save_artifact(run, stage, unit, data, result.data, config=config, result=result, lease=lease,
        elapsed=round((time.monotonic()-started)*1000), cache_key=key, model_passes=model_passes)
    stages[stage][unit] = saved
    return saved


def chapter_paths(structure, chapter_ids, *, include_groups=False):
    """Fetch unique ancestors by depth, not once for every resumed window."""
    requested = {str(key) for key in chapter_ids}
    rows, pending = {}, requested
    while pending:
        batch = {str(row["id"]):row for row in structure.nodes.filter(pk__in=pending).values("id", "parent_id", "title", "kind")}
        if set(batch) != pending:
            raise ValidationError("章节节点不属于当前正文结构。")
        rows.update(batch)
        pending = {str(row["parent_id"]) for row in batch.values() if row["parent_id"]} - rows.keys()
    paths, groups = {}, {}
    for key in requested:
        path, seen, cursor, chapter = [], set(), key, None
        while cursor:
            if cursor in seen:
                raise ValidationError("正文层级存在循环，不能编纂。")
            seen.add(cursor)
            row = rows[cursor]
            if chapter is None and row["kind"] == "chapter":
                chapter = cursor
            if row["title"]:
                path.insert(0, row["title"])
            cursor = str(row["parent_id"]) if row["parent_id"] else None
        paths[key] = path
        groups[key] = {"node_id":chapter or key, "kind":rows[chapter or key]["kind"],
            "title":rows[chapter or key]["title"]}
    return (paths, groups) if include_groups else paths


def prepare(run, lease=None):
    started = time.monotonic()
    structure = current_structure(run.document_revision, prepare=True)
    start = run.scope.get("start", 1)
    end = run.scope.get("end", run.document_revision.asset.page_count)
    nodes = list(structure.nodes.filter(kind__in=["paragraph","footnote","table","references","unresolved"], children__isnull=True, segments__page__page_number__gte=start,
        segments__page__page_number__lte=end).distinct().order_by("order").prefetch_related("segments__page"))
    source_input = {"structure_hash":structure.input_hash,"scope":run.scope,"selection_version":SOURCE_SELECTION_VERSION}
    prepared = run.artifacts.filter(stage=1, unit="source", status="succeeded").only("input_manifest", "output_hash").first()
    if (prepared and prepared.input_manifest.get("selection_version") != SOURCE_SELECTION_VERSION
            and run.artifacts.filter(stage=2).exists()):
        superseded = list(run.artifacts.filter(stage=2, status="failed").values(
            "id", "unit", "cache_key", "input_manifest", "error", "created_at", "updated_at"))
        run.error = {
            **(run.error or {}),
            "replanned_from_selection_version": prepared.input_manifest.get("selection_version"),
            "replanned_source_artifact": {
                "id": str(prepared.pk),
                "output_hash": prepared.output_hash,
                "input_manifest": prepared.input_manifest,
            },
            "superseded_failed_artifacts": [
                {**row, "id": str(row["id"]), "created_at": row["created_at"].isoformat(),
                 "updated_at": row["updated_at"].isoformat()}
                for row in superseded
            ],
        }
        run.save(update_fields=["error", "updated_at"])
    if (run.structure_id == structure.pk and prepared and prepared.input_manifest == source_input
            and "total_nodes" in run.coverage):
        # Immutable structure + identical scope: retain the coverage ledger.
        # Each agent response resumes here; rewriting a long book's complete
        # node manifest per window makes database work quadratic in book size.
        coverage = {k:v for k,v in run.coverage.items() if k != "included_nodes"}
        coverage.update(source_artifact_id=str(prepared.pk), source_manifest_hash=prepared.output_hash)
        if coverage != run.coverage:
            # Compact legacy runs once; the complete ledger stays in stage 1.
            _update_progress(run, lease, coverage=coverage)
        run.structure, run.coverage = structure, coverage
        return nodes
    manifest = [{"node_id":str(n.pk),"chapter_id":str(n.parent_id),"content_hash":n.content_hash,
        "segments":[{"page_number":s.page.page_number,"start":s.start,"end":s.end,"content_hash":s.content_hash}
                    for s in n.segments.all() if start <= s.page.page_number <= end]} for n in nodes]
    coverage = {**structure.coverage, "scope":run.scope, "included_nodes":manifest,
        "excluded_pages": list(range(1,start))+list(range(end+1,run.document_revision.asset.page_count+1)),
        "read_nodes":0, "total_nodes":len(nodes), "analysis_complete":False}
    artifact = _save_artifact(run,1,"source",source_input,coverage, lease=lease,
        elapsed=round((time.monotonic()-started)*1000))
    # Frequent progress updates must not rewrite thousands of immutable ranges.
    progress = {k:v for k,v in coverage.items() if k != "included_nodes"}
    progress.update(source_artifact_id=str(artifact.pk), source_manifest_hash=artifact.output_hash)
    _update_progress(run, lease, structure=structure, coverage=progress)
    run.structure, run.coverage = structure, progress
    return nodes


def source_rows(rows):
    """Compact adjacent OCR lines without normalizing their raw page offsets.

    Node identities remain in the coverage ledger. The model needs one source
    range per contiguous page/type, not a repeated locator around every line.
    """
    packed = []
    for row in rows:
        item = {k:row[k] for k in ("kind", "page_number", "start", "end", "text")}
        gap = row.get("gap_before")
        if (packed and gap is not None and packed[-1]["page_number"] == item["page_number"]
                and packed[-1]["kind"] == item["kind"]
                and packed[-1]["end"] + len(gap) == item["start"]):
            packed[-1]["text"] += gap + item["text"]
            packed[-1]["end"] = item["end"]
        else:
            packed.append(item)
    return packed


def analysis_data(run, chapter_path, ranges):
    return {"revision": str(run.document_revision_id), "work_id": str(run.work_id),
        "work_title": run.work.title, "parser_version": run.structure.parser_version,
        "chapter_path": chapter_path, "ranges": ranges}


def windows(nodes, config, scope=None, *, data_for_window):
    def fits(chapter_id, rows):
        packed = source_rows(rows)
        if sum(len(row["text"]) for row in packed) > ANALYSIS_SOURCE_OUTPUT_SAFE_CHARS:
            return False
        return fits_input(config, ANALYSIS_PROMPT, data_for_window(chapter_id, packed),
            ANALYSIS_SCHEMA, stage=2)
    pending, chapter, previous = [], None, None
    scope = scope or {}
    for node in nodes:
        parts = [s for s in node.segments.all() if scope.get("start",1) <= s.page.page_number <= scope.get("end",10**9)]
        chapter_id = str(node.parent_id)
        for part_index,segment in enumerate(parts):
            cursor = segment.start
            while cursor < segment.end:
                raw = {"node_id":str(node.pk),"kind":node.kind,"page_number":segment.page.page_number,"start":cursor,
                    "end":segment.end,"text":segment.page.text[cursor:segment.end],"node_complete":part_index == len(parts)-1}
                gap = segment.page.text[previous[1]:cursor] if previous and previous[0] == raw["page_number"] and previous[1] <= cursor else None
                raw["gap_before"] = gap if gap is not None and (not gap or gap.isspace()) else None
                if pending and (chapter != chapter_id or not fits(chapter_id, [*pending, raw])):
                    yield chapter, pending
                    pending = []
                if not fits(chapter_id, [raw]):
                    # Oversized paragraphs are explicit contiguous windows, never truncation.
                    if not fits(chapter_id, [{**raw, "end":cursor+1, "text":segment.page.text[cursor:cursor+1]}]):
                        raise ValidationError("单个原文字符和必要来源字段超出输入预算，未调用模型。")
                    low,high = cursor+1,segment.end
                    while low < high:
                        mid = (low+high+1)//2
                        if fits(chapter_id, [{**raw,"end":mid,"text":segment.page.text[cursor:mid]}]):
                            low = mid
                        else: high = mid-1
                    boundary = low
                    for index in range(low-1, cursor+(low-cursor)//2, -1):
                        if segment.page.text[index] in "。！？.!?\n": boundary = index+1; break
                    raw.update(end=boundary,text=segment.page.text[cursor:boundary],node_complete=False)
                if not fits(chapter_id, [raw]):
                    raise ValidationError("单个原文字符和必要来源字段超出输入预算，未调用模型。")
                chapter = chapter_id
                pending.append(raw);cursor = raw["end"]
                previous = (raw["page_number"], raw["end"])
    if pending:
        yield chapter,pending


def validate_analysis(output, source_rows):
    for field in ("summary", "argument_role", "limitations"):
        value = output.get(field, "")
        if any(isinstance(item, str) and STRUCTURE_LEAK_PATTERN.search(item) for item in (value if isinstance(value, list) else [value])):
            raise ValidationError("阶段二文本字段包含结构化字段泄漏，未记为有效分析。")
    for statement in output.get("assertions", []):
        if not str(statement.get("text") or "").strip() or not str(statement.get("predicate") or "").strip():
            raise ValidationError("学术陈述正文与谓词必须非空。")
        conditions = statement.get("conditions", {})
        if (not isinstance(conditions, dict)
                or conditions.keys() - ASSERTION_SCHEMA["properties"]["conditions"]["properties"].keys()
                or any(not isinstance(item, str) for item in conditions.values())):
            raise ValidationError("条件字段无效，请保留原意并使用约定的条件类别。")
        if not statement.get("evidence"):
            raise ValidationError("学术陈述缺少可回查的原文。")
        for evidence in statement.get("evidence", []):
            matched = next((s for s in source_rows if s["page_number"]==evidence["page_number"]
                and s["start"] <= evidence["start"] < evidence["end"] <= s["end"]),None)
            if not matched or matched["text"][evidence["start"]-matched["start"]:evidence["end"]-matched["start"]] != evidence["exact"]:
                raise ValidationError("模型引文未通过指定窗口原文回查。")


def source_only_analysis(source_rows):
    """Keep an uninterpretably short OCR range without inventing a claim.

    A one-code-point range can be produced by a page-boundary parser for a
    punctuation mark or an isolated OCR glyph. Asking the model to analyse it
    repeatedly can exhaust the decoder before it can return the required
    envelope. The exact source range remains in the artifact input manifest,
    while the empty analysis explicitly records why no semantic assertion was
    made.
    """
    return {
        "summary": "",
        "questions": [],
        "methods": [],
        "limitations": ["本窗口仅含不可独立解释的短 OCR 片段，已保留原文范围，未生成学术陈述。"],
        "argument_role": "",
        "entities": [],
        "assertions": [],
    }


def assertion_evidence(raw, pages):
    """Join adjacent quote fragments only across literal raw whitespace.

    OCR line boundaries are not separate academic sources. Different stances,
    pages and non-whitespace gaps remain distinct, with exact offsets retained.
    """
    rows = []
    for evidence in raw:
        segment = {k:v for k,v in evidence.items() if k != "stance"}
        previous = rows[-1] if rows else None
        if previous and previous["stance"] == evidence["stance"]:
            last = previous["segments"][-1]
            if last["page_number"] == segment["page_number"] and last["end"] <= segment["start"]:
                page = pages[segment["page_number"]]
                gap = page[last["end"]:segment["start"]]
                if not gap or gap.isspace():
                    last["end"] = segment["end"]
                    last["exact"] = page[last["start"]:last["end"]]
                    continue
        rows.append({"stance":evidence["stance"], "segments":[segment]})
    return rows


def compile_wiki(run, proposals, config, lease, *, synthesis=None):
    """Bounded, evidence-backed patches to work and affected identity pages.

    Entity destinations remain dependencies until an editor resolves identity.
    Existing pages provide editorial context, never new primary evidence.
    """
    assertions = [p for p in proposals if p["kind"] == "assertion"]
    proposal_map = {p["id"]:p for p in proposals}
    def source_value(value):
        if isinstance(value,dict):
            if set(value) == {"change_item"}:
                entity = proposal_map[value["change_item"]]["payload"]
                return {k:entity.get(k,"") for k in ("label","kind","definition","context")}
            return {k:source_value(v) for k,v in value.items()}
        if isinstance(value,list): return [source_value(v) for v in value]
        return value
    source_assertions = {a["id"]:{"id":proposal_fingerprint(run.document_revision_id,"assertion",a["payload"],proposal_map),
        **source_value(a["payload"])} for a in assertions}
    targets = [{"key":"work", "title":run.work.title, "work_id":str(run.work_id),
        "pages":list(m.KnowledgePage.objects.filter(work=run.work)), "assertions":assertions}]
    by_destination = {}
    for assertion in assertions:
        for dependency in set(assertion["dependencies"]):
            by_destination.setdefault(dependency, []).append(assertion)
    for entity in (p for p in proposals if p["kind"] == "entity"):
        related = by_destination.get(entity["id"], [])
        if related:
            ids = [c["id"] for c in entity["payload"].get("candidates",[])]
            targets.append({"key":entity["id"],"title":entity["payload"]["label"],"entity_id":{"change_item":entity["id"]},
                "pages":list(m.KnowledgePage.objects.filter(entity_id__in=ids)),"assertions":related})
    from catalog.services.knowledge_compilation import target_groups, check_target_batches, check_wiki_packet, wiki_context
    occupied = {page.pk for target in targets for page in target["pages"]}

    def destinations():
        yield from targets
        for group in target_groups(run):
            for page in group:
                if page.pk not in occupied:
                    yield {"key":f"page:{page.pk}", "page_id":str(page.pk), "title":page.title,
                           "scope":page.scope, "pages":[page], "assertions":assertions}
    argument_context = None
    if synthesis is not None:
        argument_context = {"output":synthesis.output, "source_artifact_hash":synthesis.output_hash,
            "last_window":int(synthesis.unit.split(":")[-1]),
            "total_windows":run.coverage.get("total_windows"), "interpretation_status":"unreviewed"}
    results = []
    budget = min(config.max_input_chars-6500, 6500)
    optimized = run.plan_version == 2
    from catalog.services.knowledge_compilation_plan import wiki_inputs, wiki_schema, validate_wiki_batch, WIKI_PROMPT
    from catalog.services.intelligence_compact import enabled as compact_enabled
    incremental = optimized and compact_enabled(config) and _execution_protocol(run) == "provider_local_prepared_v1"
    local_context = {}
    if incremental:
        for pk, data, output, checksum in run.artifacts.filter(stage=2, unit__regex=r"^window:(catalog:)?[0-9]+$",
                status__in=["succeeded", "empty"]).values_list("pk", "input_manifest", "output", "output_hash").iterator():
            if digest(output) != checksum:
                raise ValidationError("Wiki 所依赖的分析产物哈希不符。")
            local_context[str(pk)] = {"chapter_path": data["chapter_path"], "source_artifact_hash": checksum,
                "interpretation_status":"unreviewed", "scope":"source_window",
                **{k:output[k] for k in ("summary", "argument_role", "questions", "methods", "limitations") if k in output}}
    for target in destinations():
        if not target["assertions"]: continue
        if len(target["pages"]) == 1 and (target["key"] == "work" or "page_id" in target):
            target.update(page_metadata(target["pages"][0], draft=True))
        contexts, omitted = [], []
        for page in target["pages"]:
            blocks, revision = page_content(page)
            blocks, unavailable = wiki_context(page, blocks)
            omitted.extend(unavailable)
            contexts += [{"page_id":str(page.pk),"entity_id":str(page.entity_id) if page.entity_id else None,
                "revision_id":str(revision.pk) if revision else None,"block":b} for b in blocks]
        base = {"destination":{"title":target["title"],"scope":target.get("scope", ""),
                "identity_pending":target["key"] != "work" and "page_id" not in target},
            "source_revision":str(run.document_revision_id),"assertions":[],"existing_blocks":[],"omitted_context_blocks":omitted}
        if argument_context is not None:
            base["argument_context"] = argument_context
        current_ids = {source_assertions[a["id"]]["id"]:a["id"] for a in target["assertions"]}
        if incremental:
            inference_blocks = [{k:v for k,v in row.items() if k != "revision_id"} for row in contexts]
            base["destination"]["identity"] = (["work", str(run.work_id)] if target["key"] == "work"
                else ["page", target["page_id"]] if "page_id" in target else
                ["entity", source_value({"change_item":target["key"]})])
            windows = {}
            for assertion in target["assertions"]:
                windows.setdefault(assertion["source_artifact_id"], []).append(source_assertions[assertion["id"]])
            packets = []
            for source, claims in windows.items():
                context = base
                if "entity_id" in target and not target.get("page_id"):
                    if source not in local_context:
                        raise ValidationError("实体页缺少有定位的窗口论证语境。")
                    context = {**base, "argument_context":local_context[source]}
                packets.extend(wiki_inputs(context, claims, inference_blocks, config))
        elif optimized:
            packets = wiki_inputs(base, [source_assertions[a["id"]] for a in target["assertions"]], contexts, config)
        else:
            # Preserve old packets and cache keys for already-started runs.
            source_budget = budget - len(json.dumps(base, ensure_ascii=False))
            if source_budget <= 0:
                raise ValidationError("全书论证语境超过编纂输入预算；请缩短综合产物或扩大明确预算，未截断原文或综合。")
            batches, batch = [], []
            for assertion in target["assertions"]:
                source = source_assertions[assertion["id"]]
                if batch and len(json.dumps([*batch,source],ensure_ascii=False)) > source_budget:
                    batches.append(batch);batch=[]
                if len(json.dumps([source],ensure_ascii=False)) > source_budget:
                    raise ValidationError("单条学术陈述超过编纂输入预算，请扩大明确预算或缩小上游陈述范围。")
                batch.append(source)
            if batch: batches.append(batch)
            packets = []
            for batch in batches:
                data = {**base, "assertions":batch, "existing_blocks":[], "omitted_context_blocks":list(omitted)}
                for context in contexts:
                    if len(json.dumps({**data,"existing_blocks":[*data["existing_blocks"],context]},ensure_ascii=False)) <= budget:
                        data["existing_blocks"].append(context)
                    else:
                        data["omitted_context_blocks"].append(context["block"]["id"])
                packets.append(data)
        for position, data in enumerate(packets):
            legacy_prompt = (
                "为目标知识页提出一个局部patch。operation为add、replace、delete或none；replace/delete须给出已读block_id及具体理由。"
                "仅用本批有原文证据的陈述，说明与其他来源可能不同的用法或解释。"
                "argument_context是按顺序综合的未审核论证语境，须保留其中的时期变化和限定；它不能充当原文证据或增加本批陈述之外的事实。"
                "已有区块仅供避免重复，不能作为新增事实证据；省略的区块未读取，不能声称审阅整页。人物同名候选尚未合并。"
                "人工区块默认受保护，只有新原文确实要求修订时才能提出待人工处理的修改，不直接覆盖。无实质变化时operation为none。返回实际使用的assertion_ids。")
            validator = validate_wiki_batch if optimized else validate_wiki_patch
            check_wiki_packet(data)
            if incremental:
                from .knowledge_compilation_plan import read_wiki_packet
                artifacts = read_wiki_packet(run, data, config, lease)
            else:
                page_unit = f"page:{target['key']}:{position}"
                artifact = _model_artifact(run,6,page_unit,data,
                    WIKI_PROMPT if optimized else legacy_prompt, wiki_schema() if optimized else WIKI_SCHEMA,
                    config,lease,validate=lambda output:validator(output,data))
                artifacts = [(page_unit, artifact)]
            for page_unit, artifact in artifacts:
                check_wiki_packet(data)
                outputs = artifact.output["patches"] if optimized else [artifact.output]
                for patch_index, output in enumerate(outputs):
                    operation=output.get("operation","add")
                    if operation=="none" or operation=="add" and not output["text"].strip(): continue
                    refs = [current_ids[key] for key in output["assertion_ids"]]
                    current = next((c for c in contexts if c["block"]["id"]==output.get("block_id")),None) if operation!="add" else None
                    identity_key = f"wiki:{target['key']}:{position}" + (f":{patch_index}" if optimized else "")
                    if incremental:
                        identity_key = f"wiki:{page_unit}:{patch_index}"
                    block_id = current["block"]["id"] if current else str(uuid5(run.pk,identity_key))
                    payload = {"operation":operation,"block_id":block_id,"reason":output["reason"],
                        "block":{"id":block_id,"type":"analysis","text":output["text"],
                            "references":[{"type":"assertion","id":{"change_item":key}} for key in refs]}}
                    if current:
                        payload.update(page_id=current["page_id"],base_hash=digest(current["block"]),base_revision=current["revision_id"],
                            base_value=current["block"],human_protected=bool(current["block"].get("human_edited") or current["block"].get("origin") in {"human","manual","migration"}))
                        if operation=="replace":
                            payload["block"]["references"]=[*current["block"].get("references",[]),*payload["block"]["references"]]
                    dependencies = list(refs)
                    if "page_id" in target:
                        page = target["pages"][0]
                        _, revision = page_content(page)
                        payload.update(page_id=str(page.pk), base_revision=str(revision.pk) if revision else None)
                    elif target["key"] == "work":
                        payload["work_id"] = target["work_id"]
                        if target["pages"]:
                            page=target["pages"][0];_,revision=page_content(page)
                            payload.update(page_id=str(page.pk),base_revision=str(revision.pk) if revision else None)
                    else:
                        payload["entity_id"] = target["entity_id"]
                        dependencies.append(target["key"])
                    results.append({"id":str(uuid5(run.pk,"wiki:"+digest(payload))),"kind":"wiki_patch","payload":payload,
                        "dependencies":sorted(set(dependencies)),"source_artifact_id":str(artifact.pk)})
    check_target_batches(run)
    _save_artifact(run,6,"wiki",{"source_revision":str(run.document_revision_id)}, {"proposals":results},lease=lease)
    return results


def _analysis_plan_hash(run, config, structure):
    return digest([PROMPT_VERSION, ANALYSIS_SCHEMA, identity(config),
        structure.input_hash, structure.parser_version, run.scope])


def _completed_analyses(run, config, lease):
    """Resume immutable completed windows without rebuilding every OCR node.

    Read saved inputs and current immutable page text in bounded book queries.
    Every raw range and quotation is still checked; this is not output-only
    caching. Changed structure/scope/model/prompt falls back to planning.
    """
    total = run.coverage.get("total_windows", 0)
    if (not config.enabled or not total or run.coverage.get("completed_windows") != total
            or run.coverage.get("read_characters") != run.coverage.get("total_characters")):
        return None
    if run.plan_version == 2 and len(run.coverage.get("window_groups", [])) != total:
        return None
    _guard(run, lease)
    structure = current_structure(run.document_revision)
    if (not structure or structure.pk != run.structure_id
            or run.coverage.get("analysis_plan_hash") != _analysis_plan_hash(run, config, structure)):
        return None
    source = run.artifacts.filter(stage=1, unit="source", status="succeeded").only("input_manifest", "output_hash").first()
    if (not source or str(source.pk) != run.coverage.get("source_artifact_id")
            or source.output_hash != run.coverage.get("source_manifest_hash")
            or source.input_manifest != {"structure_hash":structure.input_hash,"scope":run.scope,"selection_version":SOURCE_SELECTION_VERSION}):
        return None
    receipts = {a.unit:a for a in run.artifacts.filter(stage=2, unit__regex=r"^window:[0-9]+$").only(
        "id", "run_id", "stage", "unit", "cache_key", "schema_version", "status", "input_manifest", "output", "output_hash")}
    units = run.coverage.get("window_units", [f"window:{i}" for i in range(total)])
    if len(units) != total or len(set(units)) != total or not set(units).issubset(receipts):
        return None
    analyses = [receipts[unit] for unit in units]
    page_numbers, characters = set(), 0
    for artifact in analyses:
        data = artifact.input_manifest
        protocol = _execution_protocol(run)
        call = prepare_call(config, 2, ANALYSIS_PROMPT, data, ANALYSIS_SCHEMA) if protocol == "provider_local_prepared_v1" else None
        key = _model_call_key(2, data, ANALYSIS_PROMPT, ANALYSIS_SCHEMA, config, call,
            execution_protocol=protocol)
        matches = artifact.cache_key == key
        if not matches and protocol == "provider_local_prepared_v1" and run.plan_version == 2:
            from catalog.services.intelligence_claim_repair import analysis_keys, source_archives, verified_key
            keys, _ = analysis_keys(config, data)
            matches = verified_key(artifact, keys, source_archives(run))
            if not matches:
                from catalog.services.intelligence_adaptive import decoder_config
                bounded = decoder_config(config,data["ranges"])
                matches = artifact.cache_key == _model_call_key(2,data,ANALYSIS_PROMPT,ANALYSIS_SCHEMA,bounded,call)
        if (artifact.status not in {"succeeded", "empty"} or artifact.schema_version != PROMPT_VERSION
                or not matches or data.get("revision") != str(run.document_revision_id)
                or data.get("work_id") != str(run.work_id) or data.get("work_title") != run.work.title
                or data.get("parser_version") != structure.parser_version):
            return None
        if artifact.output_hash != digest(artifact.output):
            raise ValidationError("已保存的分析产物哈希不符，不能继续编纂。")
        page_numbers.update(row["page_number"] for row in data.get("neighbor_context", []))
        for row in data["ranges"]:
            page_numbers.add(row["page_number"])
            characters += row["end"] - row["start"]
    if characters != run.coverage.get("total_characters"):
        return None
    pages = {number:(text, checksum) for number,text,checksum in run.document_revision.page_snapshots.filter(
        page_number__in=page_numbers).values_list("page_number", "text", "content_hash")}
    if set(pages) != page_numbers or any(digest(text) != checksum for text,checksum in pages.values()):
        raise ValidationError("已保存的正文快照缺失或哈希不符，不能继续编纂。")
    for artifact in analyses:
        rows = artifact.input_manifest["ranges"]
        for row in [*rows, *artifact.input_manifest.get("neighbor_context", [])]:
            text = pages[row["page_number"]][0]
            if not 0 <= row["start"] < row["end"] <= len(text) or text[row["start"]:row["end"]] != row["text"]:
                raise ValidationError("已保存的分析窗口与固定修订原文不符。")
        try:
            validate_analysis(artifact.output, rows)
        except ValidationError:
            return None  # Walk the regular validator/archival path for just these receipts.
    run.structure = structure
    run._artifact_cache[2] = receipts
    return analyses


def _restored_windows(run, planned, config):
    """Count verified receipts even when an earlier invalid window needs repair."""
    existing = {a.unit:a for a in run.artifacts.filter(stage=2, status__in=["empty", "succeeded"])}
    restored = set()
    from catalog.services.intelligence_adaptive import boundary_context
    for index,entry in enumerate(planned):
        unit = entry["unit"]
        receipt = existing.get(unit)
        if not receipt:
            continue
        data = analysis_data(run, entry["chapter_path"], entry["ranges"])
        if receipt.input_manifest.get("neighbor_context"):
            data["neighbor_context"] = boundary_context(planned, index)
        if receipt.input_manifest != data or receipt.output_hash != digest(receipt.output):
            continue
        from catalog.services.intelligence_claim_repair import analysis_keys, source_archives, verified_key
        keys, _ = analysis_keys(config, data)
        if not verified_key(receipt, keys, source_archives(run)):
            from catalog.services.intelligence_adaptive import decoder_config
            bounded = decoder_config(config,data["ranges"])
            call = prepare_call(bounded,2,ANALYSIS_PROMPT,data,ANALYSIS_SCHEMA)
            if receipt.cache_key != _model_call_key(2,data,ANALYSIS_PROMPT,ANALYSIS_SCHEMA,bounded,call):
                continue
        try:
            validate_analysis(receipt.output, entry["ranges"])
        except ValidationError:
            continue
        restored.add(unit)
    return restored


def _analyze_windows(run, config, lease):
    from catalog.services.knowledge_compilation_plan import analysis_windows
    planned = analysis_windows(run, config, lease)
    if not config.enabled:
        _update_progress(run, lease, status="waiting_configuration",stage=2)
        return
    _update_progress(run, lease, status="running",started_at=run.started_at or timezone.now(),model_identity=identity(config))
    analyses = []
    read_nodes = set()
    total_characters = sum(row["end"]-row["start"] for entry in planned for row in entry["ranges"])
    restored = _restored_windows(run, planned, config) if planned and "unit" in planned[0] else set()
    completed = set(restored)
    read_nodes.update(node for e in planned if e.get("unit") in restored for node in e["completed_node_ids"])
    read_characters = sum(x["end"]-x["start"] for e in planned if e.get("unit") in restored for x in e["ranges"])
    analysis_plan_hash = _analysis_plan_hash(run, config, run.structure)
    # Do not temporarily reset a partially read book to zero on every resume.
    window_groups = [entry["group"] for entry in planned] if run.plan_version == 2 else None
    units = [entry.get("unit", f"window:{i}") for i, entry in enumerate(planned)]
    if (planned and "unit" in planned[0] and len(restored) != run.coverage.get("completed_windows")
            or run.coverage.get("window_units", units) != units or any("unit" in e for e in planned) and "window_units" not in run.coverage
            or run.coverage.get("analysis_plan_hash") != analysis_plan_hash or run.coverage.get("total_windows") != len(planned)
            or run.coverage.get("total_characters") != total_characters
            or window_groups is not None and run.coverage.get("window_groups") != window_groups):
        run.coverage.update(total_windows=len(planned), completed_windows=len(completed), read_nodes=len(read_nodes),
            total_characters=total_characters, read_characters=read_characters, coverage_unit="unicode_code_point",
            analysis_plan_hash=analysis_plan_hash, analysis_complete=False)
        run.coverage.pop("interpretation_status", None)
        if window_groups is not None:
            run.coverage["window_groups"] = window_groups
            run.coverage["window_units"] = units
        _update_progress(run, lease, coverage=run.coverage)
    def split_rows(rows):
        """Split only at fixed source offsets when a valid JSON result is too large."""
        if len(rows) > 1:
            midpoint = sum(len(row["text"]) for row in rows) / 2
            cursor = 0
            split_at = 1
            for position, row in enumerate(rows[:-1], 1):
                cursor += len(row["text"])
                if abs(cursor - midpoint) < abs(sum(len(item["text"]) for item in rows[:split_at]) - midpoint):
                    split_at = position
            return rows[:split_at], rows[split_at:]
        row = rows[0]
        text = row["text"]
        if len(text) < 2:
            raise ValidationError("单个原文范围无法继续无损分片，模型输出预算不足。")
        midpoint = len(text) // 2
        # Split near the midpoint. A lone newline at the very beginning
        # would otherwise produce many tiny model requests on repeated retries.
        points = [position for position in range(max(1,len(text)//4), min(len(text),3*len(text)//4+1))
                  if text[position-1] in "。！？.!?;；\n \t"]
        boundary = min(points,key=lambda p:abs(p-midpoint), default=midpoint)
        left, right = dict(row), dict(row)
        left.update(end=row["start"] + boundary, text=text[:boundary])
        right.update(start=row["start"] + boundary, text=text[boundary:])
        return [left], [right]


    def persist_plan(entries):
        if run.plan_version != 2:
            return
        saved = run.artifacts.filter(stage=1, unit="windows").first()
        if not saved:
            raise ValidationError("自适应窗口计划缺少持久化范围收据。")
        ranges = [{**entry, "ranges":[{key:value for key,value in row.items() if key != "text"}
                                      for row in entry["ranges"]]} for entry in entries]
        _save_artifact(run, 1, "windows", saved.input_manifest, {**saved.output, "windows": ranges},
                       cache_key=saved.cache_key, config=config, lease=lease)

    def store_split(index, entry, left, right):
        stable = "unit" in entry
        left_entry = {**entry, "ranges":left, "completed_node_ids":[]}
        right_entry = {**entry, "ranges":right}
        if stable:
            highest = max(int(item["unit"].split(":")[1]) for item in planned)
            right_entry["unit"] = f"window:{highest+1}"
        planned[index:index + 1] = [left_entry, right_entry]
        persist_plan(planned)
        run.coverage["window_units"] = [item.get("unit", f"window:{i}") for i,item in enumerate(planned)]
        run.coverage.update(total_windows=len(planned), window_groups=[item["group"] for item in planned])
        _update_progress(run, lease, coverage=run.coverage)

    from catalog.services.intelligence_adaptive import boundary_context, decoder_config, output_limit_history, preventive_ranges, remember_output_limit
    from catalog.services.intelligence_compact import enabled as compact_enabled
    adaptive = bool(planned and "unit" in planned[0] and compact_enabled(config))
    history = output_limit_history(run, planned, config) if adaptive else {}
    protected = {u.partition(":superseded:")[0] for u in run.artifacts.filter(
        stage=2, unit__startswith="window:").values_list("unit", flat=True)} if adaptive else set()
    prior_context = set(run.artifacts.filter(stage=2, input_manifest__has_key="neighbor_context")
                        .values_list("unit", flat=True)) if adaptive else set()
    index = 0
    while index < len(planned):
        entry = planned[index]
        unit = entry.get("unit", f"window:{index}")
        chapter_path = entry["chapter_path"]
        model_rows = entry["ranges"]
        group = digest(entry["group"]) if adaptive else None
        parts = preventive_ranges(history.get(group, {}), model_rows) if adaptive and unit not in protected else None
        if parts is not None:
            store_split(index, entry, *parts)
            continue
        # A recursive length replan may eventually isolate a single OCR
        # character. Preserve that exact range as an explicit empty analysis
        # instead of invoking the model again and creating another failed
        # receipt. The source remains counted in coverage and is available for
        # later human review.
        if sum(row["end"] - row["start"] for row in model_rows) <= 1:
            data = analysis_data(run, chapter_path, model_rows)
            artifact = _save_artifact(
                run,
                2,
                unit,
                data,
                source_only_analysis(model_rows),
                config=config,
                lease=lease,
                cache_key=digest([PROMPT_VERSION, 2, unit, data, "source-only-empty-v1"]),
            )
            analyses.append(artifact)
            if unit not in completed:
                completed.add(unit)
                read_nodes.update(entry["completed_node_ids"])
                read_characters += sum(row["end"] - row["start"] for row in model_rows)
            if len(completed) > run.coverage.get("completed_windows", 0):
                run.coverage.update(read_nodes=len(read_nodes), completed_windows=len(completed), read_characters=read_characters)
                _update_progress(run, lease, coverage=run.coverage)
            index += 1
            continue
        try:
            data = analysis_data(run, chapter_path, model_rows)
            if adaptive and (unit not in protected or unit in prior_context):
                overlap = boundary_context(planned, index)
                if overlap:
                    data["neighbor_context"] = overlap
                    bounded = decoder_config(config,model_rows)
                    if not fits_input(bounded, ANALYSIS_PROMPT, data, ANALYSIS_SCHEMA, stage=2):
                        store_split(index, entry, *split_rows(model_rows))
                        continue
            repaired = None
            if "unit" in entry:
                from catalog.services.intelligence_claim_repair import repair_window
                repaired = repair_window(run,unit,data,config,lease)
            artifact = repaired or _model_artifact(run,2,unit,data,
                ANALYSIS_PROMPT, ANALYSIS_SCHEMA,config,lease,
                validate=lambda output: validate_analysis(output, model_rows))
        except (AIInvalidOutput, ValidationError) as exc:
            length_limited = isinstance(exc, AIInvalidOutput) and "输出达到长度上限" in str(exc)
            from .intelligence_source_spans import can_partition_ungrounded
            evidence_failure = (isinstance(exc, ValidationError) and run.plan_version == 2 and "unit" in entry
                                and "缺少原文句段编号" in str(exc)
                                and can_partition_ungrounded(model_rows))
            if not length_limited and not evidence_failure:
                raise
            failed = (m.CurationArtifact.objects.filter(
                run=run, stage=2, unit=unit, status="failed"
            ).order_by("-updated_at", "-id").first())
            if evidence_failure:
                from catalog.services.intelligence_source_spans import missing_batch_evidence
                if not failed or failed.input_manifest != data or not missing_batch_evidence(failed.output):
                    raise
            reason = "length" if length_limited else "ungrounded_batch"
            if failed:
                failure_hash = digest([failed.cache_key, failed.input_manifest, failed.output])
                archive_unit = f"{failed.unit}:superseded:{reason}:{failure_hash[:24]}"
                m.CurationArtifact.objects.get_or_create(
                    run=failed.run,
                    stage=failed.stage,
                    unit=archive_unit[:160],
                    defaults={
                        "cache_key": failed.cache_key,
                        "schema_version": failed.schema_version,
                        "status": "superseded",
                        "input_manifest": failed.input_manifest,
                        "execution_request": failed.execution_request,
                        "output": failed.output,
                        "output_hash": failed.output_hash,
                        "usage": failed.usage,
                        "elapsed_ms": failed.elapsed_ms,
                        "model_identity": failed.model_identity,
                        "executor_id": failed.executor_id,
                        "error": {**failed.error, "code": reason + "_replanned", "message": str(exc)[:1200]},
                    },
                )
            if adaptive and length_limited:
                remember_output_limit(history, group, model_rows)
            store_split(index, entry, *split_rows(model_rows))
            continue
        analyses.append(artifact)
        if unit not in completed:
            completed.add(unit)
            read_nodes.update(entry["completed_node_ids"])
            read_characters += sum(row["end"]-row["start"] for row in model_rows)
        if len(completed) > run.coverage.get("completed_windows", 0):
            run.coverage.update(read_nodes=len(read_nodes), completed_windows=len(completed), read_characters=read_characters)
            _update_progress(run, lease, coverage=run.coverage)
        index += 1
    return analyses


def execute(run, config, lease):
    if run.plan_version not in {1, 2}:
        raise ValidationError("此执行计划版本不受当前代码支持，未修改旧产物。")
    # A new lease must not retain in-memory receipts from an earlier attempt.
    run._artifact_cache = {}
    sentence_mode = run.scope.get("claim_reading") in {VOICE_PROTOCOL, *CONTEXT_PROTOCOLS}
    if sentence_mode:
        from .intelligence_sentence_pipeline import read_revision
        catalog_fields = run.scope.get("catalog_fields") is True
        analyses, sentence_proposals, sentence_holds = read_revision(run, config, lease, catalog_fields=catalog_fields)
    else:
        analyses = _completed_analyses(run, config, lease)
        if analyses is None:
            analyses = _analyze_windows(run, config, lease)
            if analyses is None:
                return
        else:
            _update_progress(run, lease,
                status="running", started_at=run.started_at or timezone.now(), model_identity=identity(config))
    if run.plan_version == 2:
        from catalog.services.knowledge_compilation_plan import synthesize
        summary = synthesize(run, analyses, config, lease)
    else:
        synthesis = {"summary":"","development":[],"limitations":[]}
        summary = None
        for i, artifact in enumerate(analyses):
            data = {"previous":synthesis,"next_chapter_in_order":artifact.output,"source_artifact_hash":artifact.output_hash,"position":i}
            summary = _model_artifact(run,3,f"fold:{i}",data,"按真实文献次序继续综合。保留论证发展和概念变化、相反解释及覆盖限制，不按多数意见归并。",SUMMARY_SCHEMA,config,lease)
            synthesis = summary.output
    if sentence_mode:
        entities = []
        if catalog_fields:
            from .intelligence_catalog_fields import attach_catalog_mentions
            entities, entity_ids, _ = compile_entities(run, analyses, config, lease)
            attach_catalog_mentions(analyses, sentence_proposals, entity_ids)
        _save_artifact(run, 5, "assertions", {"source_hashes":[a.output_hash for a in analyses],
            "claim_reading":run.scope["claim_reading"]}, {"proposals":sentence_proposals, "reading_reviews":sentence_holds}, lease=lease)
        proposals, held_claims = [*entities, *sentence_proposals], len(sentence_holds)
    else:
        proposals, held_claims = compile_claims(run, analyses, config, lease)
    proposals += compile_wiki(run, proposals, config, lease, synthesis=summary)
    # Repeated mentions may yield identical proposals; their evidence identity
    # remains in the fingerprint rather than a subject/predicate unique key.
    proposals = list({p["id"]:p for p in proposals}.values())
    origin = "wiki_agent" if run.execution_mode == "agent" else "wiki_compilation" if run.scope.get("compilation_id") else "intelligence"
    with transaction.atomic():
        _guard(run, lease, lock=True)
        changeset = submit_draft(run.document_revision,proposals,run.created_by,request_id=uuid5(run.pk,"changeset"),origin=origin,run=run)
        _save_artifact(run,7,"changeset",{"proposal_ids":[p["id"] for p in proposals]}, {"changeset_id":str(changeset.pk)},lease=lease)
        missing = [page for page in run.coverage.get("missing_text_pages",[]) if page not in run.coverage["excluded_pages"]]
        unresolved_claims = sum(d.get("requires_review",d["action"]=="review") for a in analyses
                                for d in a.output.get("claim_repair",{}).get("decisions",[]))
        unresolved_claims += held_claims
        run.coverage["claims_requiring_review"] = unresolved_claims
        complete = not unresolved_claims and bool(run.coverage.get("total_nodes")) and not missing and run.coverage.get("read_nodes") == run.coverage["total_nodes"]
        m.CurationRun.objects.filter(pk=run.pk,version=run.version).update(stage=8,
            status="partial" if not complete else "succeeded" if proposals else "empty",finished_at=timezone.now(),
            coverage={**run.coverage,"analysis_complete":complete,
                      "interpretation_status":"pending_human_review"})


def compile_entities(run, analyses, config, lease):
    entity_proposals, entity_items, names, candidate_cache = [], {}, {}, {}
    for artifact in analyses:
        for raw in artifact.output.get("entities",[]):
            key = digest(raw)
            if key in entity_items:
                continue
            item_id = str(uuid5(run.pk,"entity:"+key))
            lookup = (raw["label"], raw["kind"])
            if lookup not in candidate_cache:
                candidate_cache[lookup] = match_entities(*lookup)
            candidates = candidate_cache[lookup]
            comparisons = []
            if candidates:
                candidate_ids = {c["id"] for c in candidates}
                def validate_matches(output):
                    seen = [c["candidate_id"] for c in output["comparisons"]]
                    if set(seen) != candidate_ids or len(seen) != len(candidate_ids):
                        raise ValidationError("身份比较没有完整覆盖限定候选，或引用了候选之外的身份。")
                match = _model_artifact(run,4,"entity:"+key,{"proposed":raw,"bounded_candidates":candidates},
                    "逐一比较限定候选的身份、定义、语境和来源。名称相同或译名相似不足以判定同一。仅提出同一、不同或不确定的建议；每个候选恰好一项，管理员决定归并。",
                    MATCH_SCHEMA,config,lease,validate=validate_matches)
                comparisons = match.output["comparisons"]
            entity_proposals.append({"id":item_id,"kind":"entity","source_artifact_id":str(artifact.pk),"payload":{**raw,"candidates":candidates,
                "comparisons":comparisons,"identity_decision":"pending_human_review"},"dependencies":[]})
            entity_items[key] = item_id
            names.setdefault(raw["label"],[]).append(item_id)
    _save_artifact(run,4,"matches",{"entities":[p["payload"] for p in entity_proposals]}, {"proposals":entity_proposals},lease=lease)
    return entity_proposals, entity_items, names


def compile_claims(run, analyses, config, lease):
    """Interpret the ordered, immutable analysis artifacts up to the claim review boundary."""
    focused = run.scope.get("claim_reading") in FOCUSED_READINGS
    if focused:
        from catalog.services.intelligence_compact import enabled as compact_enabled
        if (not compact_enabled(config) or _execution_protocol(run) != "provider_local_prepared_v1"
                or (config.reasoning or {}).get("social_semantics") != "stl.social-semantics.v1"):
            raise ValidationError("本次主张核对须使用本地、紧凑来源编号的社科编纂配置。")
    entity_proposals, entity_items, names = compile_entities(run, analyses, config, lease)
    proposals = list(entity_proposals)
    if focused:
        from .intelligence_claim_check import PROTOCOL, compile_windows, unsupported_quantity
        reading = run.scope["claim_reading"]
        recheck_log = [] if reading in RECHECK_READINGS else None
        audited = reading in AUDITED_READINGS
        reconcile = audited or run.scope["claim_reading"] == PROTOCOL
        drafts, held = compile_windows(run, analyses, config, lease, reconcile=reconcile, **({"recheck_log": recheck_log} if recheck_log is not None else {}))
        coverage = {}
        if reading in COMPARISON_READINGS:
            from .intelligence_claim_comparison import review_comparisons
            drafts, unresolved, coverage["comparison_reviews"] = review_comparisons(run, drafts, config, lease)
            held.extend(unresolved)
        if reading in MODALITY_READINGS:
            from .intelligence_claim_modality import review_modality
            drafts, unresolved, coverage["modality_reviews"] = review_modality(run, drafts, config, lease)
            held.extend(unresolved)
        assertions, receipts = [], {}
        for artifact, payload, receipt in drafts:
            if reconcile and (quantity := unsupported_quantity(payload)):
                held.append({"source_artifact_id": str(artifact.pk), "source_output_hash": artifact.output_hash,
                             **receipt, "reason": f"所引文字未能证实数值 {quantity}，须核对原页。",
                             "original": {"text": payload["text"]}, "reading_evidence": payload["evidence"]})
                continue
            proposal_id = str(uuid5(run.pk, "assertion:" + digest(payload)))
            assertions.append({"id": proposal_id, "kind": "assertion", "payload": payload,
                               "source_artifact_id": str(artifact.pk), "dependencies": []})
            receipts[proposal_id] = receipt
        if recheck_log is not None:
            coverage["automatic_claim_rechecks"] = recheck_log
            held.extend(row for row in recheck_log if row["status"] == "unresolved")
        if audited:
            from .intelligence_claim_coverage import coverage_ledger
            ledger = coverage_ledger(analyses, assertions)
            if recheck_log is not None:
                present = {(p["source_artifact_id"],digest(p["payload"])):p["id"] for p in assertions}
                revisions = [
                    {(entry["source_artifact_id"], entry["before"]): entry for entry in coverage.get(stage, []) if entry.get("after")}
                    for stage in ("comparison_reviews", "modality_reviews")
                ]
                for row in recheck_log:
                    key = (row["source_artifact_id"], row.get("proposal_hash"))
                    for stage in revisions:
                        if edit := stage.get(key):
                            row.setdefault("later_reviews", []).append(edit["review_artifact_id"])
                            key = (key[0], edit["after"])
                    landed = present.get(key)
                    if landed:
                        row["candidate_id"] = landed
                by_input = {(r["source_artifact_id"], r["target"]["upstream"]):r for r in recheck_log
                            if "upstream" in r["target"] and r.get("candidate_id")}
                for row in ledger:
                    checked = by_input.get((row["source_artifact_id"],row["assertion_index"]))
                    if checked:
                        row["model_recheck"] = {"candidate_id":checked["candidate_id"],
                                                "artifact_id":checked["review_artifact_id"],"decision":checked["status"]}
            coverage["upstream_assertion_coverage"] = ledger
            # Group unresolved inputs by immutable window so an editor can compare
            # the variants together. No additional inference or draft promotion.
            by_window = {}
            for row in ledger:
                if row["status"] != "same_text_and_evidence" and not row.get("model_recheck"):
                    by_window.setdefault((row["source_artifact_id"], row["source_output_hash"]), []).append(row)
            for (artifact_id, output_hash), missing in by_window.items():
                held.append({"source_artifact_id": artifact_id, "source_output_hash": output_hash,
                             "reason": "旧抽取有未对应或仅有原文重叠的陈述，须核对作者、论点与适用条件。",
                             "coverage_rows": missing})
        _save_artifact(run, 5, "assertions", {"analysis_hashes": [a.output_hash for a in analyses],
                       "claim_reading": run.scope["claim_reading"]}, {"proposals": assertions, "reading_reviews": held,
                       "claim_review_receipts": receipts, "boundary_reviews": [], "attribution_reviews": [], **coverage}, lease=lease)
        return proposals + assertions, len(held)
    from .intelligence_adaptive import cut_statement_context, supported_condition_values
    from .intelligence_social import attributed_commentary, unresolved_reading
    boundary_reviews, attribution_reviews, reading_reviews = [], [], []
    cited_pages = {e["page_number"] for a in analyses for statement in a.output.get("assertions", []) for e in statement.get("evidence", [])}
    evidence_pages = dict(run.document_revision.page_snapshots.filter(page_number__in=cited_pages).values_list("page_number", "text"))
    for artifact in analyses:
        # Resolve mentions in the window that actually supplied the assertion.
        # A homonymous concept elsewhere in the book must not change attribution.
        local_names = {}
        for raw_entity in artifact.output.get("entities", []):
            local_names.setdefault(raw_entity["label"], []).append(entity_items[digest(raw_entity)])
        def mention_candidates(label):
            return list(dict.fromkeys(local_names.get(label) or names.get(label, [])))
        window_claims = []
        for claim_number, raw in enumerate(artifact.output.get("assertions",[])):
            continuation = cut_statement_context(raw, artifact.input_manifest.get("ranges", []), evidence_pages)
            if continuation:
                boundary_reviews.append({"source_artifact_id":str(artifact.pk),"source_output_hash":artifact.output_hash,
                    "claim_index":claim_number,"original":raw,"continuation":continuation})
                continue
            commentary = attributed_commentary(raw, evidence_pages)
            if commentary:
                attribution_reviews.append({"source_artifact_id":str(artifact.pk),"source_output_hash":artifact.output_hash,
                    "claim_index":claim_number,"original":raw,"evidence":commentary})
                continue
            participants, dependencies = [], []
            roles=list(dict.fromkeys([(role,raw.get(role)) for role in ("subject","object","claimant")]+[
                (p["role"],p["label"]) for p in raw.get("participants",[])]))
            for role, label in roles:
                candidates = mention_candidates(label)
                if label and len(candidates)==1:
                    dependencies.append(candidates[0]);participants.append({"role":role,"entity_id":{"change_item":candidates[0]}})
            conditions, unspecified = supported_condition_values(raw)
            payload = {"text":raw["text"],"predicate":raw["predicate"],"expression":raw["expression"],"participants":participants,
                "category":raw.get("category","proposition"),"direction":raw.get("direction","directed"),"conditions":conditions,
                "unresolved_names":list(dict.fromkeys(label for _,label in roles if label and len(mention_candidates(label)) != 1)),
                "unresolved_participants":[{"role":role,"label":label} for role,label in roles if label and len(mention_candidates(label))!=1],
                "evidence":assertion_evidence(raw["evidence"], evidence_pages)}
            if unspecified:
                payload["unspecified_condition_fields"] = unspecified
            payload["unresolved_participants"].extend(raw.get("unresolved_source_roles", []))
            payload["unresolved_participants"].extend(
                {"role":p["role"], "source_ref":p["unresolved_entity_ref"]}
                for p in raw.get("participants",[]) if p.get("unresolved_entity_ref"))
            claimant = mention_candidates(raw.get("claimant"))
            if len(claimant)==1: payload["attribution_id"]={"change_item":claimant[0]}
            window_claims.append((claim_number, payload, roles, sorted(set(dependencies))))
        if (config.reasoning or {}).get("social_semantics") == "stl.social-semantics.v1":
            from catalog.services import intelligence_compact, intelligence_social
            if intelligence_compact.enabled(config) and _execution_protocol(run) == "provider_local_prepared_v1":
                intelligence_social.interpret_window(run, [(p, roles) for _, p, roles, _ in window_claims], config, lease, artifact)
            else:
                for _, payload, roles, _ in window_claims:
                    try:
                        payload["social_context"] = intelligence_social.interpret(run, payload, config, lease,
                            source_artifact=artifact, source_mentions=roles)
                    except intelligence_social.ReadingNeedsReview as exc:
                        payload["social_reading_failure"] = exc.receipt
        for claim_number, payload, _, dependencies in window_claims:
            if review := unresolved_reading(payload):
                reading_reviews.append({"source_artifact_id": str(artifact.pk), "source_output_hash": artifact.output_hash,
                    "claim_index": claim_number, "original": artifact.output["assertions"][claim_number],
                    **review})
                continue
            proposals.append({"id":str(uuid5(run.pk,"assertion:"+digest(payload))),"kind":"assertion","payload":payload,
                "source_artifact_id":str(artifact.pk),"dependencies":dependencies})
    _save_artifact(run,5,"assertions",{"analysis_hashes":[a.output_hash for a in analyses],"boundary_check":1,
        "attribution_check":1, "condition_check":1, "semantic_reading_check":1}, {"proposals":proposals[len(entity_proposals):],
        "boundary_reviews":boundary_reviews, "attribution_reviews":attribution_reviews, "reading_reviews":reading_reviews}, lease=lease)
    return proposals, len(boundary_reviews) + len(attribution_reviews) + len(reading_reviews)

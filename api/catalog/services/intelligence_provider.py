"""One bounded map call; existing AIClient owns transport and budgets."""
import json
from ingestion.services.ai_client import AIClient, AIInvalidOutput, current_ai_configuration, structured_messages
from common.ai_runtime import AICapability

PROMPT_VERSION = "stl-wiki-v4-native-source-spans"
SOCIAL_PROMPT_VERSION = "stl-social-reading-v1"
SYSTEM = "你是有来源约束的学术编纂助手。区分主张者、作者、被引述和被批评者。只输出给定结构中的候选。没有证据则保留空数组，不补造身份、引文、偏移或关系。"
TASK = "文献与知识编纂"


def prepare_call(config, stage, prompt, data, schema, *, compact_wire=True):
    """One native packet/schema transformation for both planning and execution."""
    from copy import deepcopy
    from functools import partial
    from catalog.services import intelligence_source_spans as protocol
    from catalog.services import intelligence_source_transport as source_transport
    mode = (config.reasoning or {}).get('evidence_mode')
    transport = source_transport.configured(config.reasoning or {})
    if transport and stage == 2 and mode not in {'source_span_ids_v1', 'source_span_ids_v2'}:
        raise AIInvalidOutput('source_transport须与原source_span_ids来源协议配合使用。')
    initial_wiki = bool(stage == 6 and mode == 'source_span_ids_v2' and data.get('assertions')
        and not data.get('existing_blocks') and not data.get('omitted_context_blocks'))
    resolver = None
    if stage == 2 and mode in {'source_span_ids_v1', 'source_span_ids_v2'}:
        references = mode == 'source_span_ids_v2'
        data, schema = protocol.prepare(data, schema, entity_references=references)
        prompt = protocol.REFERENCE_PROMPT if references else protocol.PROMPT
        resolver = partial(protocol.resolve, packet=data)
        from catalog.services import intelligence_compact
        if references and compact_wire and intelligence_compact.enabled(config):
            canonical_schema = schema
            schema = intelligence_compact.wire_schema(canonical_schema)
            prompt += intelligence_compact.PROMPT

            def resolver(output, **kwargs):
                expanded = intelligence_compact.expand(output, canonical_schema)
                return protocol.resolve(expanded, packet, **kwargs)

            packet = data
        if transport:
            data = source_transport.prepare(data)
            prompt += source_transport.PROMPT
    elif stage == 3:
        from catalog.services.knowledge_compilation_plan import (
            SYNTHESIS_PLAN, SYNTHESIS_TRANSPORT_PROMPT, prepare_synthesis_packet,
        )
        if data.get('plan') == SYNTHESIS_PLAN:
            data = prepare_synthesis_packet(data)
            prompt += SYNTHESIS_TRANSPORT_PROMPT
            if compact_wire and "previous_source_hash" in data and data["source_units"]:
                from catalog.services.knowledge_compilation_plan import FOLD_UNIT_PROMPT, reference_fold_units
                data, schema, resolver = reference_fold_units(data, schema)
                prompt += FOLD_UNIT_PROMPT
    elif stage == 6 and mode == 'source_span_ids_v2':
        if initial_wiki:
            schema = deepcopy(schema)
            schema['properties']['patches']['minItems'] = 1
            prompt += ('新页面必须给出明确编纂决定：有依据则返回add草稿；若仍不适合编纂，返回一个operation为none的记录，'
                'reason说明具体原因，text为空且assertion_ids为空。不能以空patches数组省略决定。')
        data, schema, references = protocol.prepare_wiki(data, schema)
        prompt += protocol.WIKI_REFERENCE_PROMPT
        resolver = partial(protocol.resolve_wiki, references=references)
    if stage == 2 and data.get("neighbor_context"):
        prompt += ("neighbor_context 是同章同页被切开的句子上下文，只用于辨认指代和适用条件。"
                   "只提取当前 source_spans 内有据的陈述。若核心窗口不能支持归属或条件，在 limitations 中注明跨窗证据缺口。")
    compact = (config.reasoning or {}).get('compact_json', False)
    if type(compact) is not bool:
        raise AIInvalidOutput('compact_json须为布尔值。')
    if compact:
        prompt += ('输出单行紧凑JSON，不缩进、不添加结构外解释。排版紧凑不等于省略内容：'
            '保留全部规定字段、不同的有据陈述、归属、条件与相反证据；同一条目不重复输出。')
    return prompt, data, schema, resolver, initial_wiki


def fits_input(config, prompt, data, schema, *, stage=None):
    """Use transport's exact budget, including instructions, schema and output."""
    prompt, data, schema, _, _ = prepare_call(config, stage, prompt, data, schema)
    try:
        structured_messages(config=config, task=TASK, system_prompt=SYSTEM,
            document_text=prompt+"\n<source_data>"+json.dumps(data, ensure_ascii=False)+"</source_data>",
            schema=schema, strict=True)
    except AIInvalidOutput:
        return False
    return True


def configuration(profile_key=""):
    return current_ai_configuration(AICapability.CURATION_REASONING, profile_key or None)


def identity(config):
    from catalog.services.knowledge_sources import digest
    value = {"provider": config.provider, "model": config.model, "profile_key": config.profile_key,
            "transport_fingerprint": digest(config.base_url), "reasoning": config.reasoning,
            "capability": config.capability, "max_input_chars": config.max_input_chars,
            "max_output_tokens": config.max_output_tokens, "temperature": config.temperature}
    if (config.reasoning or {}).get("evidence_mode") in {"source_span_ids_v1", "source_span_ids_v2"}:
        from catalog.services.intelligence_source_spans import CONSTRAINT_VERSION
        value["source_id_constraints"] = CONSTRAINT_VERSION
    if (config.reasoning or {}).get("social_semantics") == "stl.social-semantics.v1":
        from catalog.services.intelligence_social import CODEBOOK_IDENTITY
        value["social_manifest"] = {"prompt_version": SOCIAL_PROMPT_VERSION,
            "schema_version": "stl.social-semantics.v1", "codebook": CODEBOOK_IDENTITY}
    return value


def artifact_version(stage, unit):
    return SOCIAL_PROMPT_VERSION if stage == 5 and unit.startswith("social:") else PROMPT_VERSION


def map_analysis(config, prompt, data, schema):
    from common.docetl_map import run_map
    client = AIClient(config=config)
    properties = schema.get("properties", {})
    catalog_item = properties.get("items", {}).get("items", {}).get("properties", {})
    can_split = bool({"claims", "assertions", "results", "decisions", "covered_units", "covered_assertion_ids"}
                     & properties.keys()) or set(catalog_item) == {"row", "kind", "term"}
    return run_map(config.model,prompt,data,schema,lambda text:client.generate_json(
        task=TASK,system_prompt=SYSTEM,document_text=text,
        schema=schema,prompt_version=(SOCIAL_PROMPT_VERSION if schema.get("properties", {}).get("schema_version", {}).get("const") == "stl.social-semantics.v1" else PROMPT_VERSION),strict=True, replan_on_length=can_split))

"""Ordered, bounded synthesis. Original window products remain authoritative.

Chapter batches do not depend on the preceding book summary. Only the final
ordered fold has that dependency, so an unchanged later chapter can be reused.
There is no sampling, unordered reduce or implicit parallel Provider traffic.
"""
from rest_framework.exceptions import ValidationError
from catalog.services.intelligence_provider import fits_input
from ingestion.services.ai_client import AIOutputLimit

SYNTHESIS_PLAN = "ordered-chapters-v3-lossless"
SYNTHESIS_TRANSPORT = "synthesis-evidence-dictionary-v1"
FOLD_UNIT_REFERENCES = "ordered-unit-refs-v1"
INCOMPLETE_SYNTHESIS = "综合没有按顺序覆盖本批全部来源产物，未记为完成。"


class SynthesisCoverageError(ValidationError):
    """The provider returned a missing, unknown or out-of-order source unit."""


FOLD_UNIT_PROMPT = (
    "本批每个来源都有短编号unit_ref与原始unit。逐项阅读来源，在covered_units中按阅读顺序"
    "返回实际覆盖的unit_ref。不要抄写unit的哈希。")
SYNTHESIS_TRANSPORT_PROMPT = (
    "source_transport标识无损运输表示。若有evidence_table，陈述evidence.references中的局部ID逐项指向该表的完整证据，"
    "必须读取原文、立场和定位，不能将ID当正文。分片output.records按field/index保存原分析的完整原子项；"
    "parent_unit/source_artifact_hash及fragment固定父产物与有序覆盖。entity_context是本片陈述的完整实体语境，"
    "不是新增条目。所有问题、方法、限制、身份、归属、条件及相反证据均须纳入；单片不声称覆盖父窗口其他片。")


def _synthesis_assertions(data):
    for source in data.get("sources_in_order", []):
        output = source["output"]
        if source.get("fragment"):
            yield from (row["value"] for row in output["records"]
                        if row["field"] == "assertions" and row["index"] is not None)
        else:
            yield from output.get("assertions", [])


def restore_synthesis_packet(packet):
    """Inverse of the transport-only encoding; no source or output repair."""
    from copy import deepcopy
    data = deepcopy(packet)
    if "unit_reference_protocol" in data:
        if data.pop("unit_reference_protocol") != FOLD_UNIT_REFERENCES:
            raise ValidationError("综合来源编号协议未知。")
        sources = data["sources_in_order"]
        expected = [f"u{i}" for i in range(1, len(sources) + 1)]
        if data["source_units"] != expected or [s.pop("unit_ref", None) for s in sources] != expected:
            raise ValidationError("综合来源编号与顺序不一致。")
        data["source_units"] = [s["unit"] for s in sources]
    mode = data.pop("source_transport")
    if mode == SYNTHESIS_TRANSPORT:
        evidence = data.pop("evidence_table")
        for assertion in _synthesis_assertions(data):
            if "evidence" in assertion:
                assertion["evidence"] = [deepcopy(evidence[key]) for key in assertion["evidence"]["references"]]
    elif mode != SYNTHESIS_TRANSPORT + ":inline":
        raise ValidationError("综合运输版本未知。")
    return data


def reference_fold_units(packet, schema):
    """Keep canonical source IDs on the input and validate the model's own sequence."""
    from copy import deepcopy
    sources = packet["sources_in_order"]
    units = packet["source_units"]
    if (units != [row["unit"] for row in sources] or len(units) != len(set(units))
            or "unit_reference_protocol" in packet or any("unit_ref" in row for row in sources)):
        raise ValidationError("综合输入的来源身份缺失、重复或与顺序不一致。")
    refs = [f"u{i}" for i in range(1, len(units) + 1)]
    mapping = dict(zip(refs, units))
    transport = {**packet, "unit_reference_protocol": FOLD_UNIT_REFERENCES, "source_units": refs,
                 "sources_in_order": [{**row, "unit_ref": ref} for row, ref in zip(sources, refs)]}
    schema = deepcopy(schema)
    schema["properties"]["covered_units"]["items"] = {"type": "string", "enum": refs}

    def resolve(output):
        returned = output.get("covered_units")
        if not isinstance(returned, list) or returned != refs:
            raise SynthesisCoverageError(INCOMPLETE_SYNTHESIS)
        return {**output, "covered_units": [mapping[ref] for ref in returned]}

    return transport, schema, resolve


def prepare_synthesis_packet(data):
    """Deduplicate exact evidence objects only when the complete encoding shrinks."""
    from copy import deepcopy
    import json
    if "source_transport" in data or "evidence_table" in data:
        raise ValidationError("综合运输输入已经编码，不能重复转换。")
    inline = {**deepcopy(data), "source_transport": SYNTHESIS_TRANSPORT + ":inline"}
    packed = {**deepcopy(data), "source_transport": SYNTHESIS_TRANSPORT}
    table, keys = {}, {}
    for assertion in _synthesis_assertions(packed):
        if "evidence" not in assertion:
            continue
        if not isinstance(assertion["evidence"], list):
            raise ValidationError("综合原始证据须为完整数组，不能猜测引用。")
        references = []
        for evidence in assertion["evidence"]:
            fingerprint = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
            if fingerprint not in keys:
                key = keys[fingerprint] = f"q{len(keys)+1}"
                table[key] = evidence
            references.append(keys[fingerprint])
        assertion["evidence"] = {"references": references}
    packed["evidence_table"] = table
    result = min((inline, packed), key=lambda value: len(json.dumps(value, ensure_ascii=False)))
    if restore_synthesis_packet(result) != data:
        raise ValidationError("综合运输不能完整还原原产物，未发送模型。")
    return result


def stage2_planning_config(config):
    """An opt-in smaller analysis window, without changing later-stage budgets."""
    from dataclasses import replace
    reasoning = config.reasoning or {}
    if "stage2_max_input_chars" not in reasoning:
        return config
    limit = reasoning["stage2_max_input_chars"]
    if type(limit) is not int or not 0 < limit <= config.max_input_chars:
        raise ValidationError("stage2_max_input_chars须为正整数且不超过当前profile的max_input_chars。")
    return replace(config, max_input_chars=limit)


def _window_coverage(entries):
    """Compare source coordinates and chapter membership independent of split points."""
    spans, completed_nodes = [], []
    for entry in entries:
        chapter = {k: v for k, v in entry.items() if k not in {"unit", "ranges", "completed_node_ids"}}
        completed_nodes.extend((chapter, node) for node in entry["completed_node_ids"])
        for row in entry["ranges"]:
            location = (chapter, {k: v for k, v in row.items() if k not in {"start", "end"}})
            start, end = row["start"], row["end"]
            if end <= start:
                return None
            if spans and spans[-1][0] == location and spans[-1][2] == start:
                spans[-1][2] = end
            else:
                spans.append([location, start, end])
    return (spans, completed_nodes) if spans else None


def _completed_split_plan(run, current):
    """Reuse a finished stage-two plan when comparing later claim protocols."""
    from catalog.models import CurationArtifact
    from catalog.services.knowledge_sources import digest

    if (not run.scope.get("claim_reading") or "prior_window_plan" in current.output
            or current.output.get("reading_plan_version") != "native-chapters-adaptive-v1"):
        return None
    candidates = CurationArtifact.objects.filter(
        stage=1, unit="windows", status="succeeded", schema_version=current.schema_version,
        run__document_revision_id=run.document_revision_id, run__edition_id=run.edition_id,
        run__structure_id=run.structure_id, run__plan_version=run.plan_version,
        run__stage__gte=3, run__created_by_id=run.created_by_id,
    ).exclude(run=run).exclude(run__status="canceled").select_related("run").order_by("-updated_at")[:4]
    entries = current.output["windows"]
    source_coverage = None
    for prior in candidates:
        if prior.output_hash != digest(prior.output):
            continue
        old = prior.output.get("windows", [])
        if len(old) <= len(entries) or prior.output.get("reading_plan_version") != current.output.get("reading_plan_version"):
            continue
        # The source manifest incorporates scope, including downstream claim settings.
        # All source coordinates and all other planning inputs must still match.
        old_inputs, new_inputs = dict(prior.input_manifest), dict(current.input_manifest)
        for inputs in (old_inputs, new_inputs):
            inputs["scope"] = {k: v for k, v in inputs["scope"].items() if k != "claim_reading"}
            inputs.pop("source_manifest_hash", None)
        if old_inputs != new_inputs or prior.run.coverage.get("completed_windows") != len(old):
            continue
        sources = list(CurationArtifact.objects.filter(
            run_id__in=(run.pk, prior.run_id), stage=1, unit="source", status="succeeded"
        ).only("run_id", "output", "output_hash"))
        expected = {run.pk: current.input_manifest.get("source_manifest_hash"),
                    prior.run_id: prior.input_manifest.get("source_manifest_hash")}
        if len(sources) != 2 or any(digest(a.output) != a.output_hash or a.output_hash != expected[a.run_id] for a in sources):
            continue
        if {k:v for k,v in sources[0].output.items() if k != "scope"} != {k:v for k,v in sources[1].output.items() if k != "scope"}:
            continue
        source_coverage = source_coverage or _window_coverage(entries)
        if not source_coverage or _window_coverage(old) != source_coverage:
            continue
        old_units = {e["unit"]: e for e in old}
        if len(old_units) != len(old):
            continue
        accepted = prior.run.artifacts.filter(stage=2, status__in=("empty", "succeeded")).values_list("unit", flat=True)
        if not set(old_units).issubset(accepted):
            continue
        current_units = {e["unit"]: e for e in entries}
        locked = run.artifacts.filter(stage=2, status__in=("empty", "succeeded")).values_list("unit", flat=True)
        if all(unit in old_units and old_units[unit] == current_units.get(unit) for unit in locked):
            return prior
    return None


def analysis_windows(run, config, lease):
    """Persist range planning once, including before all windows have finished.

    The plan contains offsets, not a second copy of the book. Each resume reads
    and verifies immutable page text; it does not rebuild thousands of OCR nodes.
    """
    from django.conf import settings
    from catalog.services import intelligence as runner
    from catalog.services.knowledge_sources import current_structure, digest
    from catalog.services.intelligence_provider import identity
    planning_config = stage2_planning_config(config)
    structure = current_structure(run.document_revision)
    def inputs():
        value = {"structure_id":str(structure.pk), "structure_hash":structure.input_hash,
            "source_manifest_hash":run.coverage.get("source_manifest_hash"),
            "scope":run.scope, "model":identity(config), "selection":runner.SOURCE_SELECTION_VERSION,
            "context_tokens":settings.INTELLIGENCE_CONTEXT_TOKENS, "planner":"ranges-v2-exact-provider-packet"}
        if planning_config is not config:
            value["stage2_max_input_chars"] = planning_config.max_input_chars
        return value
    saved = run.artifacts.filter(stage=1, unit="windows", status="succeeded").first() if run.plan_version == 2 else None
    from catalog.services.intelligence_compact import enabled
    native = run.plan_version == 2 and config.enabled and enabled(config)
    def finalize(entries, already_planned=False):
        if not native or already_planned:
            return entries
        from catalog.services.intelligence_chapters import reading_groups
        locked = set(run.artifacts.filter(stage=2, status__in=["succeeded", "empty"]).values_list("unit", flat=True))
        for index, entry in enumerate(entries):
            entry.setdefault("unit", f"window:{index}")
        next_number = max([len(entries)-1, *(int(e["unit"].split(":")[1]) for e in entries)]) + 1
        entries = reading_groups(structure, entries, locked)
        from catalog.services.intelligence_adaptive import repack
        entries = repack(run, entries, locked, config, planning_config)
        for entry in entries:
            if entry["unit"] is None:
                entry["unit"] = f"window:{next_number}"
                next_number += 1
        return entries

    def save(entries):
        ranges = [{**entry, "ranges":[{k:v for k,v in row.items() if k != "text"} for row in entry["ranges"]]} for entry in entries]
        output = {"windows":ranges}
        if native:
            output["reading_plan_version"] = "native-chapters-adaptive-v1"
        return runner._save_artifact(run, 1, "windows", inputs(), output, lease=lease)

    def restore(saved):
        if saved.output_hash != digest(saved.output):
            raise ValidationError("窗口范围计划哈希不符，不能继续编纂。")
        if native:
            prior = _completed_split_plan(run, saved)
            if prior is not None:
                saved = runner._save_artifact(
                    run, 1, "windows", saved.input_manifest,
                    {**saved.output, "windows": prior.output["windows"], "prior_window_plan": str(prior.pk)},
                    config=config, lease=lease, cache_key=saved.cache_key,
                )
        entries = saved.output["windows"]
        numbers = {r["page_number"] for entry in entries for r in entry["ranges"]}
        snapshots = list(run.document_revision.page_snapshots.filter(page_number__in=numbers)
            .values_list("page_number", "text", "content_hash"))
        pages = {number:text for number,text,_ in snapshots}
        if set(pages) != numbers or any(digest(text) != checksum for _,text,checksum in snapshots):
            raise ValidationError("窗口计划引用的正文快照缺失或哈希不符。")
        for entry in entries:
            for row in entry["ranges"]:
                text = pages[row["page_number"]]
                if not 0 <= row["start"] < row["end"] <= len(text):
                    raise ValidationError("窗口计划原文范围无效。")
                row["text"] = text[row["start"]:row["end"]]
        run.structure = structure
        if native and saved.output.get("reading_plan_version") != "native-chapters-adaptive-v1":
            entries = finalize(entries)
            save(entries)
        return entries

    if (saved and structure and run.structure_id == structure.pk and saved.input_manifest == inputs()):
        return restore(saved)
    nodes = runner.prepare(run, lease)
    structure = run.structure
    if not config.enabled:
        return None
    paths, groups = runner.chapter_paths(structure, (str(node.parent_id) for node in nodes), include_groups=True)
    planned = list(runner.windows(nodes, planning_config, run.scope,
        data_for_window=lambda chapter, ranges: runner.analysis_data(run, paths[chapter], ranges)))
    entries = [{"chapter_path":paths[chapter], "group":groups[chapter],
        "completed_node_ids":sorted({r["node_id"] for r in rows if r["node_complete"]}),
        "ranges":runner.source_rows(rows)} for chapter, rows in planned]
    entries = finalize(entries)
    if run.plan_version == 2:
        saved = save(entries)
        if native and run.scope.get("claim_reading"):
            return restore(saved)
    return entries

CHAPTER_PROMPT = (
    "按sources_in_order的真实原文次序综合本章的这些连续窗口，全部纳入，不抽样。"
    "保留论证发展、主张者、相反解释、概念用法变化及条件；不得按多数意见归并。"
    "这可能只是章内连续范围，不声称读完其他窗口。covered_units须按顺序完整返回source_units。")
FOLD_PROMPT = (
    "在previous基础上按sources_in_order的文献次序继续综合全部给定章节范围。"
    "保留作者论证的发展、前后限定、相反解释、归属及覆盖局限，不按多数意见归并。"
    "covered_units须按顺序完整返回本批source_units；前文已综合范围由previous_source_hash固定。")
WIKI_PROMPT = (
    "一次审阅目标页面与本批全部有原文证据的陈述，返回最多8个局部patch；相关论证可合并成区块。"
    "这是生成待审核知识草稿的任务：若existing_blocks为空且本批包含与目标有关的实质内容，应提出add草稿，"
    "不要把页面尚不存在或内容尚未人工审核误解为没有可编纂的变化。只有缺乏相关依据或确已被现有内容覆盖时才不提出修改。"
    "仅使用本批assertions的id，covered_assertion_ids须按输入顺序完整列出所有陈述id，"
    "无实质变化时patches为空数组。每个patch包含operation、text、reason、assertion_ids；"
    "replace/delete另须提供实际读取的block_id，一批不得反复修改同一区块。"
    "argument_context只是未审核全书论证语境，不能代替原文证据或增加本批陈述之外的事实。"
    "保留主张者、时间变化、条件和相反解释；已有区块仅供避免重复，不作为新增事实证据。"
    "省略的区块未读，不能声称审阅整页；同名身份仍待管理员区分，人工正文受保护，"
    "修改仅为有明确新证据与理由的待审建议。")


def wiki_schema():
    from catalog.services.intelligence import WIKI_SCHEMA, STRING
    return {"type":"object", "required":["patches", "covered_assertion_ids"], "properties":{
        "patches":{"type":"array", "maxItems":8, "items":WIKI_SCHEMA},
        "covered_assertion_ids":{"type":"array", "items":STRING}}}


WIKI_COVERAGE_ERROR = "编纂结果没有覆盖本批全部陈述，未记为完成。"


class WikiCoverageError(ValidationError):
    """At least one original assertion was missed or read out of order."""


def read_wiki_packet(run, data, config, lease):
    from catalog.services.intelligence import _model_artifact
    from catalog.services.knowledge_sources import digest

    from catalog.services.knowledge_compilation import check_wiki_packet
    check_wiki_packet(data)
    unit = "page:" + digest(data)
    try:
        artifact = _model_artifact(run, 6, unit, data, WIKI_PROMPT, wiki_schema(), config, lease,
            validate=lambda output: validate_wiki_batch(output, data))
    except (AIOutputLimit, WikiCoverageError):
        claims = data["assertions"]
        if len(claims) < 2:
            raise
        middle = len(claims) // 2
        for group in (claims[:middle], claims[middle:]):
            yield from read_wiki_packet(run, {**data, "assertions": group}, config, lease)
        return
    yield unit, artifact
    # A receipt can acknowledge every input while the proposed text cites just
    # the first. Revisit only the uncited claims for a new work page. A reasoned
    # no-change decision still stands, and existing editorial pages stay intact.
    identity = data.get("destination", {}).get("identity", [])
    if identity[:1] != ["work"] or data["existing_blocks"] or data["omitted_context_blocks"]:
        return
    cited = {key for patch in artifact.output["patches"] if patch.get("operation", "add") != "none"
             for key in patch["assertion_ids"]}
    remaining = [a for a in data["assertions"] if a["id"] not in cited]
    if cited and remaining:
        for start in range(0, len(remaining), 3):
            yield from read_wiki_packet(run, {**data, "assertions": remaining[start:start + 3]}, config, lease)


def validate_wiki_batch(output, data):
    from catalog.services.intelligence import validate_wiki_patch
    if output.get("covered_assertion_ids") != [a["id"] for a in data["assertions"]]:
        raise WikiCoverageError(WIKI_COVERAGE_ERROR)
    patches = output.get("patches")
    if not isinstance(patches, list) or len(patches) > 8:
        raise ValidationError("单批知识页修改超出约定范围。")
    changed, additions = set(), set()
    for patch in patches:
        validate_wiki_patch(patch, data)
        if patch.get("operation", "add") in {"replace", "delete"}:
            key = patch["block_id"]
            if key in changed:
                raise ValidationError("同一批不能反复修改同一区块。")
            changed.add(key)
        elif patch.get("operation", "add") == "add" and patch.get("text", "").strip():
            text = patch["text"].strip()
            if text in additions:
                raise ValidationError("同一批重复提出相同新增正文。")
            additions.add(text)


def wiki_inputs(base, assertions, contexts, config):
    """Pack whole claims using the actual transport budget; account for omissions."""
    schema = wiki_schema()
    template = {**base, "plan":"page-batches-v2", "assertions":[], "existing_blocks":[],
        "omitted_context_blocks":[*base.get("omitted_context_blocks", []), *[c["block"]["id"] for c in contexts]]}
    if not fits_input(config, WIKI_PROMPT, template, schema, stage=6):
        raise ValidationError("全书论证语境与页面引用清单超过编纂输入预算；未截断，请调整明确预算。")
    batches, batch = [], []
    claim_limit=8 if (config.reasoning or {}).get('evidence_mode')=='source_span_ids_v2' else None
    for assertion in assertions:
        candidate = {**template, "assertions":[*batch, assertion]}
        if batch and ((claim_limit and len(batch)>=claim_limit) or not fits_input(config, WIKI_PROMPT, candidate, schema, stage=6)):
            batches.append(batch)
            batch = []
        if not fits_input(config, WIKI_PROMPT, {**template, "assertions":[assertion]}, schema, stage=6):
            raise ValidationError("单条完整陈述与论证语境超过编纂预算，未裁剪来源。")
        batch.append(assertion)
    if batch:
        batches.append(batch)
    for batch in batches:
        data = {**template, "assertions":batch}
        for context in contexts:
            candidate = {**data, "existing_blocks":[*data["existing_blocks"], context],
                "omitted_context_blocks":[key for key in data["omitted_context_blocks"] if key != context["block"]["id"]]}
            if fits_input(config, WIKI_PROMPT, candidate, schema, stage=6):
                data = candidate
        yield data


def summary_schema():
    from catalog.services.intelligence import SUMMARY_SCHEMA, STRING
    return {"type":"object", "required":[*SUMMARY_SCHEMA["required"], "covered_units"],
        "properties":{**SUMMARY_SCHEMA["properties"], "covered_units":{"type":"array", "items":STRING}}}


def validate_synthesis(output, data):
    if output.get("covered_units") != data["source_units"]:
        raise SynthesisCoverageError(INCOMPLETE_SYNTHESIS)


def _input(sources, **context):
    return {**context, "source_units":[s["unit"] for s in sources], "sources_in_order":sources}


def _summary(artifact):
    return {key:artifact.output[key] for key in ("summary", "development", "limitations")}


def reconstruct_analysis_fragments(sources):
    """Require every original record once, in order, under the same parent hash."""
    from copy import deepcopy
    from catalog.services.knowledge_sources import digest
    if not sources:
        raise ValidationError("综合分片为空。")
    first, result, cursor, active_field = sources[0], {}, 0, None
    for position, source in enumerate(sources):
        fragment = source["fragment"]
        records = source["output"]["records"]
        if (source["parent_unit"] != first["parent_unit"]
                or source["source_artifact_hash"] != first["source_artifact_hash"]
                or fragment != {"index":position, "count":len(sources), "start":cursor,
                    "end":cursor+len(records), "total_records":first["fragment"]["total_records"]}
                or not records):
            raise ValidationError("综合分片次序、父产物或覆盖范围不完整。")
        for row in records:
            field, index = row["field"], row["index"]
            if field != active_field:
                if field in result:
                    raise ValidationError("综合分片重复或重排字段。")
                active_field = field
            if index is None:
                if field in result:
                    raise ValidationError("综合分片重复标量字段。")
                result[field] = deepcopy(row["value"])
            else:
                if type(index) is not int or index != len(result.setdefault(field, [])):
                    raise ValidationError("综合分片缺失、重排或重复原子项。")
                result[field].append(deepcopy(row["value"]))
        cursor += len(records)
    if cursor != first["fragment"]["total_records"] or digest(result) != first["source_artifact_hash"]:
        raise ValidationError("综合分片无法还原完整父产物。")
    return result


def _analysis_fragments(item, config):
    """Keep complete scalar/list items; never split a claim or guess missing data."""
    from catalog.services.knowledge_sources import digest
    output, schema = item["output"], summary_schema()
    if digest(output) != item["source_artifact_hash"]:
        raise ValidationError("综合父产物哈希不符。")
    def fits(source):
        return (fits_input(config, CHAPTER_PROMPT,
                _input([source], chapter=item["chapter"], plan=SYNTHESIS_PLAN), schema, stage=3)
            and fits_input(config, FOLD_PROMPT, _input([source],
                previous={"summary":"", "development":[], "limitations":[]},
                previous_source_hash="", plan=SYNTHESIS_PLAN), schema, stage=3))
    if fits(item):
        return [item]
    records = [{"field":field, "index":index, "value":entry}
        for field, value in output.items()
        for index, entry in (enumerate(value) if isinstance(value, list) and value else [(None, value)])]
    def part(rows, index, count, start):
        labels = set()
        for row in rows:
            if row["field"] == "assertions" and row["index"] is not None:
                claim = row["value"]
                labels.update(claim.get(role) for role in ("subject", "object", "claimant"))
                labels.update(p.get("label") for p in claim.get("participants", []))
        return {**item, "unit":f"{item['unit']}:part:{index}", "parent_unit":item["unit"],
            "fragment":{"index":index, "count":count, "start":start,
                "end":start+len(rows), "total_records":len(records)},
            "output":{"records":rows},
            "entity_context":[e for e in output.get("entities", []) if e.get("label") in labels]}
    batches, batch, start = [], [], 0
    for row in records:
        # Maximal ordinal/count digits reserve the final manifest overhead.
        if batch and not fits(part([*batch, row], len(records), len(records), start)):
            batches.append(batch)
            start += len(batch)
            batch = []
        if not fits(part([row], len(records), len(records), start)):
            raise ValidationError(f"综合原子项 {item['unit']}/{row['field']}[{row['index']}] 超过完整输入预算；"
                "blocked_requires_fragment，未裁剪原文、字段或实体语境。")
        batch.append(row)
    if batch:
        batches.append(batch)
    sources, start = [], 0
    for index, rows in enumerate(batches):
        source = part(rows, index, len(batches), start)
        if not fits(source):
            raise ValidationError("综合最终分片仍超过完整预算，未调用模型。")
        sources.append(source)
        start += len(rows)
    if reconstruct_analysis_fragments(sources) != output:
        raise ValidationError("综合分片未保留全部原始字段。")
    return sources


def chapter_batches(analyses, groups, config, *, lossless=False, units=None):
    """The same read-only input planner is used by execution and preflight."""
    schema = summary_schema()
    if len(groups) != len(analyses):
        raise ValidationError("章节分组与实际读取窗口不一致，不能综合。")
    units = units if units is not None else [f"window:{i}" for i in range(len(analyses))]
    if len(units) != len(analyses) or len(set(units)) != len(units):
        raise ValidationError("窗口身份缺失或重复。")
    sources = []
    for index, artifact in enumerate(analyses):
        if artifact.unit != units[index]:
            raise ValidationError("分析窗口存在缺失或次序错误，不能综合。")
        group = groups[index]
        item = {"unit":artifact.unit, "source_artifact_hash":artifact.output_hash,
            "first_window":index, "window":index, "chapter":group, "output":artifact.output}
        sources.extend(_analysis_fragments(item, config) if lossless else [item])
    pending, current = [], None
    plan = SYNTHESIS_PLAN if lossless else "ordered-chapters-v2"
    stage = 3 if lossless else None
    for item in sources:
        group = item["chapter"]
        if pending and (group != current or not fits_input(config, CHAPTER_PROMPT,
                _input([*pending, item], chapter=group, plan=plan), schema, stage=stage)):
            yield _input(pending, chapter=current, plan=plan)
            pending = []
        current = group
        if not fits_input(config, CHAPTER_PROMPT,
                _input([item], chapter=group, plan=plan), schema, stage=stage):
            raise ValidationError("单个完整分析产物超过综合输入预算；请调整明确预算，未裁剪产物。")
        pending.append(item)
    if pending:
        yield _input(pending, chapter=current, plan=plan)


def summarize_chapter_batch(run, data, config, lease, *, lossless):
    from catalog.services.intelligence import _model_artifact
    from catalog.services.knowledge_sources import digest

    sources = data["sources_in_order"]
    start, end = sources[0]["window"], sources[-1]["window"]
    unit = f"chapter:{digest(data['source_units'])}:{end}" if lossless else f"chapter:{start}:{end}"
    try:
        artifact = _model_artifact(run, 3, unit, data, CHAPTER_PROMPT, summary_schema(), config, lease,
            validate=lambda output: validate_synthesis(output, data))
    except (AIOutputLimit, SynthesisCoverageError):
        if not lossless or len(sources) == 1:
            raise
        # Preserve the failed receipt and the order of both complete halves.
        middle = len(sources) // 2
        parts = []
        for group in (sources[:middle], sources[middle:]):
            packet = _input(group, chapter=data["chapter"], plan=data["plan"])
            parts.extend(summarize_chapter_batch(run, packet, config, lease, lossless=lossless))
        return parts
    return [{"unit":artifact.unit, "source_artifact_hash":artifact.output_hash,
             "first_window":start, "window":end, "chapter":data["chapter"], "output":_summary(artifact)}]


def synthesize(run, analyses, config, lease):
    from catalog.services.intelligence import _model_artifact, _execution_protocol
    from catalog.services.knowledge_sources import digest
    lossless = ((config.reasoning or {}).get("evidence_mode") == "source_span_ids_v2"
        and _execution_protocol(run) == "provider_local_prepared_v1")
    plan = SYNTHESIS_PLAN if lossless else "ordered-chapters-v2"
    stage = 3 if lossless else None
    schema, chapters, raw_units = summary_schema(), [], set()
    for data in chapter_batches(analyses, run.coverage.get("window_groups", []), config, lossless=lossless,
                                units=run.coverage.get("window_units")):
        sources = data["sources_in_order"]
        if len(sources) == 1 and not sources[0].get("fragment"):
            # No separate model call just to paraphrase one existing analysis.
            chapters.append(sources[0])
            raw_units.add(sources[0]["unit"])
            continue
        chapters.extend(summarize_chapter_batch(run, data, config, lease, lossless=lossless))

    previous, previous_hash, summary, cursor = {"summary":"", "development":[], "limitations":[]}, "", None, 0
    stop = len(chapters)
    while cursor < len(chapters):
        start = cursor
        batch = []
        context = {"previous":previous, "previous_source_hash":previous_hash, "plan":plan}
        while cursor < stop:
            candidate = _input([*batch, chapters[cursor]], **context)
            if not fits_input(config, FOLD_PROMPT, candidate, schema, stage=stage):
                if not batch:
                    source = chapters[cursor]
                    if (lossless and source["unit"] in raw_units
                            and fits_input(config, FOLD_PROMPT, _input([], **context), schema, stage=stage)):
                        # One complete raw window was skipped above. Summarize it
                        # once, independently of previous; never recursively trim.
                        raw_units.remove(source["unit"])
                        packet = _input([source], chapter=source["chapter"], plan=plan)
                        chapters[cursor], = summarize_chapter_batch(run, packet, config, lease, lossless=lossless)
                        continue
                    raise ValidationError("已综合语境与下一完整章节产物超过输入预算，未截断任何一项。")
                break
            batch.append(chapters[cursor])
            cursor += 1
        data = _input(batch, **context)
        unit = f"fold:{digest(data['source_units'])}:{batch[-1]['window']}" if lossless else f"fold:{batch[-1]['window']}"
        try:
            summary = _model_artifact(run, 3, unit, data,
                FOLD_PROMPT, schema, config, lease,
                validate=lambda output:validate_synthesis(output, data))
        except (AIOutputLimit, SynthesisCoverageError):
            if not lossless or len(batch) < 2:
                raise
            # Retry a smaller ordered prefix with exactly the same prior summary.
            # Only a validated prefix can advance the cursor or previous_hash.
            stop, cursor = start + len(batch) // 2, start
            continue
        previous, previous_hash = _summary(summary), summary.output_hash
        stop = len(chapters)
    return summary

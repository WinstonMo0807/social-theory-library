"""Small, versioned codebooks and the second-pass social interpretation contract."""
from catalog.services.knowledge_sources import digest
from catalog.services.social_semantics import (
    SCHEMA_VERSION, SEMANTIC_STATUSES, SPEECH_MODES, STANCES, evidence_map, validate_social_candidate,
)

CODEBOOK = {
    "id": "stl-social-reading", "version": "1",
    "attribution": "以当前命题claim为单位。文本作者、发言者、被引者和对象分开；仅从给定已解析身份选择，未解析者留null并说明。引述方式与相对命题的立场分轴。甲转述乙批评丙，保存父子层级；不能推断甲赞同乙或丙。译者注、导言和行动者自称不归给原作者。",
    "usage": "先定位原词的具体出现和上下文，再提出局部义项。相同译名、作者或相似向量都不证明同义；保留多个可辩护候选及排除证据。全局sense_id、sense_revision、placement均null。没有出现的词不能伪造出现，地方分类与分析概念分开。",
    "qualifiers": "保留并非、仅在、除非、可能及例外，逐项指向claim或归属节点并附证据。不得删掉条件变成一般命题。成文/出版/研究对象/田野时间分开，年份无依据留null。缺页/OCR错误和解释争议分别记原因。",
    "classification": "学科、传统、研究对象、方法分别编码；work/chapter/passage粒度分开。作者身份或出版分类不能决定每段分类。缺少证据不等于否定，标签可多值；supported不能是空集合。",
    "judgment": "可核实事实、操作性类别、解释争议分别判断。supported仅表示材料支持本候选，不表示世界真值或人工审核。uncertain/disputed/insufficient_evidence/not_applicable都须给简短可核对原因。不能输出审核、发布、置信概率或改变权限。",
}
CODEBOOK_IDENTITY = {"id": CODEBOOK["id"], "version": CODEBOOK["version"], "sha256": digest(CODEBOOK)}


def _object(properties, required=None):
    return {"type": "object", "additionalProperties": False, "properties": properties,
            "required": list(properties if required is None else required)}


TEXT = {"type": "string"}
NULL_ID = {"type": ["string", "null"]}
REFS = {"type": "array", "items": TEXT, "maxItems": 128}
STATUS = {"type": "string", "enum": sorted(SEMANTIC_STATUSES)}
STATE = {"semantic_status": STATUS, "reason": TEXT}


def schema(evidence_ids=None, *, entity_ids=None, revision_id=None):
    references = REFS
    if evidence_ids is not None:
        keys = sorted(set(evidence_ids))
        references = {"type": "array", "maxItems": min(len(keys), 128),
                      "items": {"type": "string", "enum": keys} if keys else TEXT}
    entity = NULL_ID if entity_ids is None else {"enum": [None, *sorted(set(entity_ids))]}
    revision = TEXT if revision_id is None else {"const": str(revision_id)}
    cited = {**references, "minItems": 1} if evidence_ids is not None else references
    attribution = _object({"id": TEXT, "parent_id": NULL_ID,
        **{k: entity for k in ("text_author_id", "speaker_id", "quoted_id", "object_id")},
        "proposition_id": {"const": "claim"}, "speech_mode": {"enum": sorted(SPEECH_MODES)},
        "stance": {"enum": sorted(STANCES)}, "evidence": cited, **STATE})
    qualifier_fields = {"id": TEXT, "target_id": TEXT, "text": TEXT, "scope": TEXT, "evidence": cited, **STATE}
    years = _object({"start": {"type": ["integer", "null"]}, "end": {"type": ["integer", "null"]}})
    qualifier = {"anyOf": [
        _object({"kind": {"enum": ["condition", "negation", "exception", "modality", "scope"]},
                 **qualifier_fields, "time_role": {"type": "null"}, "interval": {"type": "null"}}),
        _object({"kind": {"const": "time"}, **qualifier_fields,
                 "time_role": {"enum": ["composition", "publication", "study_object", "fieldwork"]},
                 "interval": {"anyOf": [{"type": "null"}, years]}}),
    ]}
    sense = _object({"id": TEXT, "sense_id": {"type": "null"}, "sense_revision": {"type": "null"},
        **{k: TEXT for k in ("definition", "applicability", "exclusions")},
        "supporting_evidence": cited, "opposing_evidence": references, **STATE})
    usage = _object({"id": TEXT, "term": TEXT, "language": TEXT, "evidence": cited,
        "context_evidence": cited, "interpretation": TEXT, "placement": {"type": "null"},
        "sense_candidates": {"type": "array", "maxItems": 8, "items": sense}, **STATE})
    classification = _object({"granularity": {"enum": ["work", "chapter", "passage"]},
        "axis": {"enum": ["discipline", "tradition", "object", "method"]},
        "labels": {"type": "array", "maxItems": 16, "items": _object({"label": TEXT, "evidence": cited})}, **STATE})
    return _object({"schema_version": {"const": SCHEMA_VERSION}, "codebook": {"const": CODEBOOK_IDENTITY},
        "source_revision_id": revision, "context_evidence": cited,
        "processing_status": {"enum": ["complete", "partial", "failed"]}, "semantic_status": STATUS,
        "unresolved_reason": TEXT,
        **{key: {"type": "array", "maxItems": 32, "items": value} for key, value in
           (("attributions", attribution), ("qualifiers", qualifier), ("usages", usage), ("classifications", classification))}})


def validate(payload, revision, actor, evidence, allowed_entity_ids=()):
    from rest_framework.exceptions import ValidationError
    if payload.get("codebook") != CODEBOOK_IDENTITY:
        raise ValidationError("编码手册身份不符，不能混用不同规则的候选。")
    result = validate_social_candidate(payload, revision=revision, actor=actor, evidence=evidence,
                                      allowed_entity_ids=allowed_entity_ids)
    texts = {}
    def original(key):
        if key not in texts:
            row = evidence[key]
            if row.get("anchor_id"):
                from catalog.models import EvidenceAnchor
                from catalog.services.knowledge_sources import locator
                texts[key] = locator(EvidenceAnchor.objects.get(pk=row["anchor_id"]), actor, editorial=True)["exact"]
            else:
                texts[key] = "\n".join(segment["exact"] for segment in row["segments"])
        return texts[key]
    for usage in result.get("usages", []):
        if not any(usage["term"] in original(key) for key in usage["evidence"]):
            raise ValidationError("用法原词没有出现在所引原文中；译义另存候选，不能虚构出现。")
    return result


def add_window_context(payload, ranges):
    """Exact nearby slices within the already read window; never a guessed page."""
    originals = [segment for row in payload["evidence"] for segment in row.get("segments", [])]
    known = {(s["page_number"], s["start"], s["end"]) for s in originals}
    added, used = [], 0
    for segment in originals:
        for row in ranges:
            if row["page_number"] != segment["page_number"] or not row["start"] <= segment["start"] < segment["end"] <= row["end"]:
                continue
            start, end = max(row["start"], segment["start"] - 600), min(row["end"], segment["end"] + 600)
            key = (row["page_number"], start, end)
            if key in known or used + end - start > 12000:
                continue
            exact = row["text"][start-row["start"]:end-row["start"]]
            if len(exact) != end - start:
                raise ValueError("已读窗口文字与范围不一致。")
            added.append({"stance": "context", "segments": [{"page_number": row["page_number"],
                "start": start, "end": end, "exact": exact}]})
            known.add(key)
            used += end - start
    payload["evidence"].extend(added)
    return {"policy": "within-read-window-600-chars-v1", "extra_char_budget": 12000,
            "extra_chars": used, "full_chapter_read": False, "additional_ranges": len(added)}


def claim_packet(run, payload, source_artifact, source_mentions):
    context = add_window_context(payload, source_artifact.input_manifest.get("ranges", []))
    evidence = evidence_map(payload["evidence"])
    packet = {"claim": payload["text"], "source_revision_id": str(run.document_revision_id),
              "codebook": CODEBOOK, "codebook_identity": CODEBOOK_IDENTITY,
              "evidence": evidence, "allowed_entities": [], "context_coverage": context,
              "source_artifact_id": str(source_artifact.pk), "source_output_hash": source_artifact.output_hash,
              "source_mentions_pending_identity_review": [{"role": role, "label": label} for role, label in source_mentions if label],
              "unresolved_participants": payload.get("unresolved_participants", []),
              "claim_fields": {k:payload[k] for k in ("predicate", "expression", "category", "direction", "conditions")}}
    return packet


READING_PROMPT = (
    "按codebook逐项编码。证据数组逐项只填本条的完整局部编号，如e0。说明写在reason中。未解析实体一律null，不能按书籍作者猜发言者。待审提及只供解释，在reason中说明具体人名及其证据，不能把提及编号当正式身份。"
    "先检查已读上下文是否足够；不足保留partial/insufficient_evidence，给出缺少内容。归属根节点的parent_id为null，嵌套引述才填父归属节点的id。只返回指定候选JSON。"
)


class ReadingNeedsReview(Exception):
    def __init__(self, receipt):
        self.receipt = receipt
        super().__init__(receipt["error"]["message"])


def interpret_packet(run, packet, config, lease):
    from rest_framework.exceptions import ValidationError
    from ingestion.services.ai_client import AIOutputLimit
    from catalog.services.intelligence import _execution_protocol, _model_artifact, _model_call_key
    from catalog.services.intelligence_provider import artifact_version, identity

    evidence = packet["evidence"]
    output_schema = schema(evidence, entity_ids=packet["allowed_entities"], revision_id=run.document_revision_id)
    unit = "social:" + digest([packet, READING_PROMPT, output_schema, identity(config)])
    key = _model_call_key(5, packet, READING_PROMPT, output_schema, config, None,
        version=artifact_version(5, unit), execution_protocol=_execution_protocol(run))

    def rejected():
        failed = run.artifacts.filter(stage=5, unit=unit, cache_key=key, status="failed").first()
        if not failed or failed.input_manifest != packet:
            return None
        error = failed.error or {}
        if not (error.get("code") == "ValidationError" and failed.output
                or error.get("code") == "AIOutputLimit" and error.get("partial_sha256")):
            return None
        return {"failed_artifact_id": str(failed.pk), "cache_key": key, "error": error,
                "rejected_output_sha256": digest(failed.output) if failed.output else error["partial_sha256"]}

    prior = rejected()
    if prior:
        raise ReadingNeedsReview(prior)
    try:
        result = _model_artifact(run, 5, unit, packet, READING_PROMPT, output_schema, config, lease,
            validate=lambda output: validate(output, run.document_revision, run.created_by, evidence))
    except (ValidationError, AIOutputLimit) as exc:
        failed = rejected()
        if failed:
            raise ReadingNeedsReview(failed) from exc
        raise
    return result.output


def unresolved_reading(payload):
    if failure := payload.get("social_reading_failure"):
        return {"reason": "model_reading_rejected", **failure}
    reading = payload.get("social_context")
    if not reading:
        return None
    uncertain = [row for field in ("attributions", "qualifiers") for row in reading.get(field, [])
                 if row.get("semantic_status") not in {"supported", "not_applicable"}]
    if (reading.get("processing_status") != "complete" or reading.get("semantic_status") != "supported" or uncertain):
        return {"reason": "social_reading_unresolved", "reading": reading}
    return None


def interpret(run, payload, config, lease, *, source_artifact, source_mentions=()):
    return interpret_packet(run, claim_packet(run, payload, source_artifact, source_mentions), config, lease)


BATCH_PROMPT = (
    "按同一原文窗口的codebook逐条解释claims，不合并命题。按id返回独立结果。"
    "各条evidence是从局部编号e0等到共享原文表sources的映射；结果的证据数组逐项只填本条完整的局部编号，如e0。证据解释另写在reason中。"
    "保留嵌套引述、否定、条件、例外及证据立场。归属根节点的parent_id为null，嵌套引述才填父归属节点的id。未解析身份留null，材料不足说明原因。"
)


def batch_packet(packets):
    sources, keys, claims = {}, {}, []
    for index, packet in enumerate(packets):
        refs = {}
        for local, row in packet["evidence"].items():
            fingerprint = digest(row)
            if fingerprint not in keys:
                key = keys[fingerprint] = f"s{len(sources)}"
                sources[key] = row
            refs[local] = keys[fingerprint]
        claims.append({"id": f"c{index}", "evidence": refs,
                       **{k: packet[k] for k in ("claim", "source_mentions_pending_identity_review",
                            "unresolved_participants", "context_coverage", "claim_fields")}})
    first = packets[0]
    return {"version": "social-shared-evidence-v1", "claims": claims, "sources": sources,
            **{k: first[k] for k in ("source_revision_id", "source_artifact_id", "source_output_hash",
                                      "codebook", "codebook_identity", "allowed_entities")}}


def batch_reading_schema(claims, fixed):
    ids = [claim["id"] for claim in claims]
    keys = {key for claim in claims for key in claim["evidence"]}
    item_schema = schema(keys, entity_ids=[])
    # These constants come from the verified input packet.
    for field in fixed:
        del item_schema["properties"][field]
        item_schema["required"].remove(field)
    return _object({"results":{"type":"array","minItems":len(ids),"maxItems":len(ids),
        "items":_object({"id":{"type":"string","enum":ids},"reading":item_schema})}})


def interpret_window(run, records, config, lease, artifact):
    """Share static evidence once per request, persist and validate each result separately."""
    from rest_framework.exceptions import ValidationError
    from catalog.services.intelligence import _model_artifact, _save_artifact
    from catalog.services.intelligence_provider import fits_input, identity
    from ingestion.services.ai_client import AIInvalidOutput

    fixed = {"schema_version": SCHEMA_VERSION, "codebook": CODEBOOK_IDENTITY,
             "source_revision_id": str(run.document_revision_id)}
    pending = []
    model = identity(config)
    existing = {row.unit:row for row in run.artifacts.filter(stage=5,
        unit__startswith="reading:" + str(artifact.pk) + ":", status="succeeded")}
    for payload, roles in records:
        packet = claim_packet(run, payload, artifact, roles)
        unit = "reading:" + str(artifact.pk) + ":" + digest([packet, model, "social-shared-evidence-v1"])
        receipt = existing.get(unit)
        if receipt and receipt.output_hash == digest(receipt.output) and receipt.input_manifest == packet:
            payload["social_context"] = validate(receipt.output, run.document_revision, run.created_by, packet["evidence"])
        else:
            pending.append((unit, packet, payload))

    def save(record, output):
        unit, packet, payload = record
        payload["social_context"] = validate(output, run.document_revision, run.created_by, packet["evidence"])
        _save_artifact(run, 5, unit, packet, payload["social_context"], config=config, lease=lease)

    def process(batch):
        data = batch_packet([r[1] for r in batch])
        if len(batch) == 1:
            try:
                output = interpret_packet(run, batch[0][1], config, lease)
            except ReadingNeedsReview as exc:
                batch[0][2]["social_reading_failure"] = exc.receipt
            else:
                save(batch[0], output)
            return
        answer_schema = batch_reading_schema(data["claims"], fixed)
        if fits_input(config, BATCH_PROMPT, data, answer_schema):
            try:
                result = _model_artifact(run, 5, "social-batch:" + digest(data), data,
                    BATCH_PROMPT, answer_schema, config, lease)
            except AIInvalidOutput:
                pass  # The whole response was unreadable. Retry smaller groups.
            else:
                by_id = {}
                for row in result.output["results"]:
                    by_id.setdefault(row["id"], []).append(row["reading"])
                remaining = []
                for i, record in enumerate(batch):
                    readings = by_id.get(f"c{i}", [])
                    if len(readings) == 1:
                        try:
                            save(record, {**readings[0], **fixed})
                        except ValidationError:
                            pass
                        else:
                            continue
                    remaining.append(record)
                if len(remaining) < len(batch):
                    if remaining:
                        process(remaining)
                    return
        mid = len(batch) // 2
        process(batch[:mid])
        process(batch[mid:])

    for start in range(0, len(pending), 4):
        process(pending[start:start + 4])
def attributed_commentary(claim, pages):
    """Hold a direct quotation when its own cited sentence describes the purported speaker."""
    import re

    speaker = "".join((claim.get("claimant") or "").split())
    if claim.get("expression") != "direct_quote" or not speaker:
        return None
    evidence = sorted(claim.get("evidence", []), key=lambda e: (e["page_number"], e["start"]))
    if not evidence or len({e["page_number"] for e in evidence}) != 1:
        return None
    page = evidence[0]["page_number"]
    text = pages.get(page, "")
    if any(text[e["start"]:e["end"]] != e["exact"] for e in evidence):
        return None
    if any(a["end"] != b["start"] for a, b in zip(evidence, evidence[1:])):
        return None
    start, end = evidence[0]["start"], evidence[-1]["end"]
    before = text[:start]
    if any(before.rfind(left) > before.rfind(right) for left, right in (("“", "”"), ("「", "」"), ("『", "』"))):
        return None
    exact = text[start:end]
    phrase = "".join(exact.split())
    if not re.match(r"^(?:但问题是|然而问题在于|问题在于|值得注意的是)[，,：:]?"
                    + re.escape(speaker) + r"(?:所)?(?:提倡|主张|建议|批评|倡导)的", phrase):
        return None
    return {"reason":"commentary_about_attributed_speaker", "page_number":page, "start":start,
            "end":end, "exact":exact, "claimant":speaker}

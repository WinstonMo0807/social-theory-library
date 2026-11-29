"""Strict, source-bound machine interpretations; never editorial confirmation.

Evidence references address the caller's verified local collection, not model-
selected source IDs. The existing assertion/placement remains authoritative.
"""
from copy import deepcopy
import re
from uuid import UUID

from rest_framework.exceptions import ValidationError

from catalog.services.knowledge_sources import digest, locator, require_revision_access


SCHEMA_VERSION = "stl.social-semantics.v1"
SEMANTIC_STATUSES = {"supported", "uncertain", "disputed", "insufficient_evidence", "not_applicable"}
SPEECH_MODES = {"direct_quote", "paraphrase", "author_analysis", "actor_category", "translator_note", "unknown"}
STANCES = {"supports", "opposes", "qualifies", "uncommitted", "unknown"}


def _object(value, keys, required=()):
    if not isinstance(value, dict) or set(value) - set(keys) or set(required) - set(value):
        raise ValidationError("社科候选包含未知字段或缺少必要字段。")
    return value


def _text(value, *, limit=4000, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise ValidationError("社科候选文字为空、过长或类型错误。")
    return value


def _rows(value, limit=64):
    if not isinstance(value, list) or len(value) > limit:
        raise ValidationError("社科候选集合超过本次预算或类型错误。")
    return value


def _choice(value, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValidationError("社科候选使用了未定义的判断类别。")
    return value


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError("社科候选身份无效。") from None


def _key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise ValidationError("候选局部标识无效。")
    return value


def _status(row):
    status = _choice(row.get("semantic_status"), SEMANTIC_STATUSES)
    reason = _text(row.get("reason", ""), empty=True)
    if status != "supported" and not reason.strip():
        raise ValidationError("未知、争议或不适用判断须记录原因。")


def evidence_map(rows):
    """Deterministic IDs shared by extraction, prepare/save and export."""
    return {f"e{i}": row for i, row in enumerate(_rows(rows, 128))}


def _verified_evidence(evidence, revision, actor):
    from catalog.models import EvidenceAnchor, RevisionPage
    if not isinstance(evidence, dict) or len(evidence) > 128:
        raise ValidationError("证据集合无效或超过预算。")
    pages = {}
    for key, row in evidence.items():
        _key(key)
        if not isinstance(row, dict):
            raise ValidationError("证据须为服务端提供的定位对象。")
        if row.get("anchor_id"):
            anchor = EvidenceAnchor.objects.select_related("document_revision__asset__edition__work").filter(
                pk=_uuid(row["anchor_id"]), document_revision=revision).first()
            if anchor is None:
                raise ValidationError("证据不属于本次正文修订。")
            locator(anchor, actor, editorial=True)
            continue
        segments = _rows(row.get("segments"), 32)
        if not segments:
            raise ValidationError("证据没有原文片段。")
        for segment in segments:
            if not isinstance(segment, dict):
                raise ValidationError("原文片段格式错误。")
            number = segment.get("page_number")
            start, end, exact = segment.get("start"), segment.get("end"), segment.get("exact")
            if type(number) is not int or number < 1 or type(start) is not int or type(end) is not int:
                raise ValidationError("原文页码或字符范围错误。")
            if number not in pages:
                pages[number] = RevisionPage.objects.filter(document_revision=revision, page_number=number).first()
            page = pages[number]
            if (page is None or start < 0 or end <= start or end > len(page.text)
                    or not isinstance(exact, str) or page.text[start:end] != exact
                    or digest(page.text) != page.content_hash):
                raise ValidationError("社科解释所引文字与不可变原文不一致。")
    return set(evidence)


def validate_social_candidate(payload, *, revision, actor, evidence, allowed_entity_ids=()):
    """Validate only; no snapshots, identities, reviews or publication are created.

    allowed_entity_ids is obtained by the service from resolved participants or
    authorized identity candidates. A model cannot grant itself another entity.
    Non-null global sense IDs are deliberately rejected until such identities
    exist in the authoritative schema; local sense alternatives remain usable.
    """
    require_revision_access(revision, actor, editorial=True)
    result = deepcopy(_object(payload, {
        "schema_version", "codebook", "source_revision_id", "context_evidence",
        "processing_status", "semantic_status", "unresolved_reason", "attributions",
        "qualifiers", "usages", "classifications",
    }, {"schema_version", "codebook", "source_revision_id", "context_evidence",
        "processing_status", "semantic_status"}))
    if result["schema_version"] != SCHEMA_VERSION or _uuid(result["source_revision_id"]) != str(revision.pk):
        raise ValidationError("社科候选schema或正文修订不匹配。")
    codebook = _object(result["codebook"], {"id", "version", "sha256"}, {"id", "version", "sha256"})
    _text(codebook["id"], limit=80)
    _text(codebook["version"], limit=80)
    if not isinstance(codebook["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", codebook["sha256"]):
        raise ValidationError("编码手册须有准确SHA256身份。")
    _choice(result["processing_status"], {"complete", "partial", "failed"})
    _choice(result["semantic_status"], SEMANTIC_STATUSES)
    reason = _text(result.get("unresolved_reason", ""), empty=True)
    if (result["processing_status"] != "complete" or result["semantic_status"] != "supported") and not reason.strip():
        raise ValidationError("未完成或无法确定的判断须记录具体原因。")
    valid_refs = _verified_evidence(evidence, revision, actor)
    allowed_ids = {_uuid(value) for value in allowed_entity_ids}

    def refs(values, *, required=True):
        values = _rows(values, 128)
        if any(not isinstance(v, str) or v not in valid_refs for v in values) or len(set(values)) != len(values):
            raise ValidationError("解释引用了未授权或重复的原文标识。")
        if required and not values:
            raise ValidationError("解释必须包含具体原文依据。")

    refs(result["context_evidence"])
    frames = {}
    for row in _rows(result.get("attributions", []), 32):
        _object(row, {"id", "parent_id", "text_author_id", "speaker_id", "quoted_id", "object_id",
            "proposition_id", "speech_mode", "stance", "evidence", "semantic_status", "reason"},
            {"id", "proposition_id", "speech_mode", "stance", "evidence", "semantic_status"})
        key = _key(row["id"])
        if key == "claim" or key in frames:
            raise ValidationError("归属节点标识重复或占用保留标识。")
        frames[key] = row
        if row["proposition_id"] != "claim":
            raise ValidationError("归属必须对应当前陈述。")
        for field in ("text_author_id", "speaker_id", "quoted_id", "object_id"):
            if row.get(field) is not None and _uuid(row[field]) not in allowed_ids:
                raise ValidationError("归属使用了服务端未解析的实体。")
        _choice(row["speech_mode"], SPEECH_MODES)
        _choice(row["stance"], STANCES)
        _status(row)
        refs(row["evidence"])
    for key, row in frames.items():
        parent, visited = row.get("parent_id"), {key}
        while parent is not None:
            if not isinstance(parent, str) or parent not in frames or parent in visited:
                raise ValidationError("嵌套引述父节点缺失或形成循环。")
            visited.add(parent)
            parent = frames[parent].get("parent_id")
    qualifier_ids = set()
    for row in _rows(result.get("qualifiers", [])):
        _object(row, {"id", "target_id", "kind", "text", "scope", "evidence", "time_role",
            "interval", "semantic_status", "reason"},
            {"id", "target_id", "kind", "text", "scope", "evidence", "semantic_status"})
        key = _key(row["id"])
        if key in qualifier_ids:
            raise ValidationError("限定条件标识重复。")
        qualifier_ids.add(key)
        if not isinstance(row["target_id"], str) or row["target_id"] not in {"claim", *frames}:
            raise ValidationError("限定或否定缺少明确作用对象。")
        _choice(row["kind"], {"condition", "negation", "exception", "modality", "scope", "time"})
        _text(row["text"])
        _text(row["scope"])
        refs(row["evidence"])
        _status(row)
        if row["kind"] == "time":
            _choice(row.get("time_role"), {"composition", "publication", "study_object", "fieldwork"})
            if row.get("interval") is not None:
                interval = _object(row["interval"], {"start", "end"}, {"start", "end"})
                for value in interval.values():
                    if value is not None and (type(value) is not int or not -10000 <= value <= 10000):
                        raise ValidationError("时间区间须为有依据的年份或未知。")
                if interval["start"] is not None and interval["end"] is not None and interval["start"] > interval["end"]:
                    raise ValidationError("时间区间起止颠倒。")
        elif row.get("time_role") is not None or row.get("interval") is not None:
            raise ValidationError("非时间条件不能附带时间角色。")
    usage_ids = set()
    for row in _rows(result.get("usages", [])):
        _object(row, {"id", "term", "language", "evidence", "context_evidence", "interpretation",
            "placement", "sense_candidates", "semantic_status", "reason"},
            {"id", "term", "language", "evidence", "context_evidence", "interpretation", "sense_candidates", "semantic_status"})
        key = _key(row["id"])
        if key in usage_ids:
            raise ValidationError("概念用法局部标识重复。")
        usage_ids.add(key)
        _text(row["term"], limit=240)
        _text(row["language"], limit=32)
        _text(row["interpretation"])
        refs(row["evidence"])
        refs(row["context_evidence"])
        _status(row)
        # The authoritative page/item/revision mapping is assigned after save,
        # never by extraction. An opaque supplied mapping cannot pass review.
        if row.get("placement") is not None:
            raise ValidationError("编排身份须由保存回执绑定，不能由模型指定。")
        sense_ids = set()
        for sense in _rows(row["sense_candidates"], 8):
            _object(sense, {"id", "sense_id", "sense_revision", "definition", "applicability", "exclusions",
                "supporting_evidence", "opposing_evidence", "semantic_status", "reason"},
                {"id", "definition", "applicability", "exclusions", "supporting_evidence", "opposing_evidence", "semantic_status"})
            key = _key(sense["id"])
            if key in sense_ids:
                raise ValidationError("义项候选标识重复。")
            sense_ids.add(key)
            if sense.get("sense_id") is not None or sense.get("sense_revision") is not None:
                raise ValidationError("尚未建立权威全局义项，须保留本地候选。")
            for field in ("definition", "applicability", "exclusions"):
                _text(sense[field], empty=field == "exclusions")
            refs(sense["supporting_evidence"])
            refs(sense["opposing_evidence"], required=False)
            _status(sense)
    for row in _rows(result.get("classifications", []), 32):
        _object(row, {"granularity", "axis", "labels", "semantic_status", "reason"},
            {"granularity", "axis", "labels", "semantic_status"})
        _choice(row["granularity"], {"work", "chapter", "passage"})
        _choice(row["axis"], {"discipline", "tradition", "object", "method"})
        _status(row)
        for label in _rows(row["labels"], 16):
            _object(label, {"label", "evidence"}, {"label", "evidence"})
            _text(label["label"], limit=240)
            refs(label["evidence"])
        if row["semantic_status"] == "supported" and not row["labels"]:
            raise ValidationError("已支持的分类不能缺少标签。")
    return result

"""Reversible stage-two wire names. Canonical artifacts keep the complete schema."""
from rest_framework.exceptions import ValidationError


def enabled(config):
    from django.conf import settings
    options = config.reasoning or {}
    return (settings.MAC_INTELLIGENCE_ENABLED and isinstance(options, dict)
            and options.get("compact_json") is True
            and options.get("evidence_mode") == "source_span_ids_v2")


# Keep semantic categories readable. Repeated structural keys use short names.
NAMES = {
    "summary": "sum", "questions": "q", "methods": "m", "limitations": "lim",
    "argument_role": "arg", "entities": "ent", "assertions": "claims",
    "label": "name", "kind": "type", "definition": "def", "context": "ctx",
    "text": "t", "predicate": "p", "expression": "x", "category": "cat",
    "direction": "dir", "claimant_ref": "who", "subject_ref": "sub",
    "object_ref": "obj", "conditions": "cond", "participants": "actors",
    "entity_ref": "ref", "evidence": "ev", "span_ids": "ids",
}
PROMPT = (
    "紧凑协议v1：sum/q/m/lim/arg是概要、问题、方法、限制与论证作用。ent用局部ref登记身份，"
    "def/ctx只写原文所示定义及语境。claims中t是命题，p是谓词，x是表达身份，"
    "who/sub/obj分别是主张者、主体、客体的局部ref，actors记录其余参与者，ev用ids和stance。"
    "每条保留否定、反例、限定与归属。cond只写有依据的类别和原意，其他有据条件用other。"
    "同一身份只登记一次；不可因同名而合并不同身份。研究问题、方法和限制按原文填写。"
)


def wire_schema(schema):
    if schema.get("type") == "array":
        return {**schema, "items": wire_schema(schema["items"])}
    if "properties" not in schema:
        return schema
    return {**schema, "additionalProperties": False,
            "required": [NAMES.get(k, k) for k in schema.get("required", [])],
            "properties": {NAMES.get(k, k): wire_schema(v) for k, v in schema["properties"].items()}}


def expand(value, schema):
    if schema.get("type") == "array" and isinstance(value, list):
        return [expand(item, schema["items"]) for item in value]
    if "properties" not in schema:
        return value
    fields = schema["properties"]
    inverse = {NAMES.get(name, name): name for name in fields}
    if not isinstance(value, dict) or value.keys() - inverse.keys():
        raise ValidationError("紧凑分析包含未知字段或对象格式无效。")
    if any(NAMES.get(name, name) not in value for name in schema.get("required", [])):
        raise ValidationError("紧凑分析缺少必要字段。")
    return {inverse[k]: expand(v, fields[inverse[k]]) for k, v in value.items()}

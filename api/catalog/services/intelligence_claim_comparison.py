"""Review explicit comparative clauses against the draft they directly support."""
from copy import deepcopy
from dataclasses import replace
import re

from rest_framework.exceptions import ValidationError

from catalog.services.intelligence_provider import fits_input
from catalog.services.knowledge_sources import digest
from catalog.services.social_semantics import evidence_map
from ingestion.services.ai_client import AIInvalidOutput


PROTOCOL = "evidence_check_v4_comparisons"
REVERSAL = re.compile(r"反过来|相反|颠倒|逆转|恰好倒转|背道而驰|\b(?:reversing|opposite|contrary|conversely)\b", re.I)
PROMPT = (
    "判断原句的比较条件是否限定 draft 所说的那一项观察。draft 可能仅是相关话题。"
    "如果紧密对应且草稿漏写这一条件，选择对应的原文短语编号。短语须能看出和什么比较、方向如何。"
    "若原句仅举例、反驳的是另一项主张，或草稿已经写出这个条件，选择 skip。看不清选 review。"
)


def comparison_options(payload):
    if REVERSAL.search(" ".join([payload["text"], *payload.get("conditions", {}).values()])):
        return {}
    options = {}
    for key, evidence in evidence_map(payload["evidence"]).items():
        if evidence.get("stance") != "supports":
            continue
        for segment in evidence.get("segments", []):
            text = segment["exact"]
            for match in re.finditer(r"(?:^|[。！？.!?]\s+)([^,，;；。！？.!?]{4,140})[,，]", text):
                phrase = match.group(1).strip()
                if REVERSAL.search(phrase) and phrase not in {row["phrase"] for row in options.values()}:
                    options[f"c{len(options)}"] = {"evidence": key, "phrase": phrase, "sentence": text}
    return options


def apply_comparison(payload, option, revision, actor):
    from catalog.services.intelligence_social import validate
    updated = deepcopy(payload)
    key, phrase = option["evidence"], option["phrase"]
    evidence = evidence_map(updated["evidence"])
    if key not in evidence or not any(phrase in s["exact"] for s in evidence[key]["segments"]):
        raise ValidationError("比较条件在所引原页找不到。")
    qualifiers = updated["social_context"]["qualifiers"]
    ids = {q["id"] for q in qualifiers}
    number = len(ids) + 1
    while f"q{number}" in ids:
        number += 1
    qualifiers.append({"id":f"q{number}", "target_id":"claim", "kind":"scope",
                       "text":phrase, "scope":phrase, "evidence":[key], "semantic_status":"supported",
                       "reason":"", "time_role":None, "interval":None})
    updated["social_context"] = validate(updated["social_context"], revision, actor, evidence)
    current = updated["conditions"].get("scope", "")
    updated["conditions"]["scope"] = "\n".join(filter(None, [current, phrase]))
    return updated


def review_comparisons(run, drafts, config, lease):
    from catalog.services.intelligence import _model_artifact

    checked, held, ledger = [], [], []
    bounded = replace(config, max_output_tokens=min(96, config.max_output_tokens))
    for artifact, payload, trace in drafts:
        options = comparison_options(payload)
        if not options:
            checked.append((artifact, payload, trace))
            continue
        packet = {"protocol":PROTOCOL, "source":str(artifact.pk), "source_hash":artifact.output_hash,
                  "revision":str(run.document_revision_id), "draft":payload["text"],
                  "conditions":payload.get("conditions", {}), "options":options}
        schema = {"type":"object","properties":{"decision":{"type":"string","enum":["review","skip",*options]}},
                  "required":["decision"],"additionalProperties":False}
        row = {"source_artifact_id":str(artifact.pk), "source_output_hash":artifact.output_hash,
               "before":digest(payload), "status":"unresolved"}
        ledger.append(row)
        try:
            if not fits_input(bounded, PROMPT, packet, schema):
                raise ValidationError("这段比较超出单次阅读范围。")
            receipt = _model_artifact(run, 5, "claim-comparison:"+digest(packet), packet, PROMPT, schema, bounded, lease)
            row["review_artifact_id"] = str(receipt.pk)
            decision = receipt.output["decision"]
            if decision == "skip":
                row["status"] = "skip"
            elif decision in options:
                payload = apply_comparison(payload, options[decision], run.document_revision, run.created_by)
                trace = {**trace, "comparison_artifact_id":str(receipt.pk)}
                row.update(status="added_scope", after=digest(payload), original_phrase=options[decision]["phrase"])
            else:
                raise ValidationError("这句话比较了什么、是否限定这条论点，仍待核对。")
        except (AIInvalidOutput, ValidationError) as error:
            row["reason"] = str(error)
            held.append({**row, "original":{"text":payload["text"]}, "reading_evidence":payload["evidence"]})
        checked.append((artifact, payload, trace))
    return checked, held, ledger

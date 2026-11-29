"""Verify a draft's completed change against explicit ongoing change in a cited sentence."""

from copy import deepcopy
from dataclasses import replace
import re

from catalog.services.intelligence_provider import fits_input
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIInvalidOutput


PROTOCOL = "evidence_check_v4_qualifiers"
PROMPT = (
    "对照 draft、conditions 和来源选项。只有原句说的是同一项变化，且能独立表达草稿的"
    "核心判断、说话者和所有必要条件时，才选它的编号。被选的整句将直接替换草稿正文。"
    "变化已经完成与仍在发生含义不同。若比较的是不同对象、只给背景或需要拼接才成立，选 review。"
)
ONGOING = re.compile(r"(?:正在|逐渐|逐步|日益|正)(成为|形成|转向|演变为|转变为)")
COMPLETED = re.compile(r"(?:已经|已然|已)(?:经)?(成为|形成|转向|演变为|转变为)")


def ongoing_sources(payload):
    # A different predicate, assigned speaker or relation cannot be replaced by
    # a source sentence under this narrow protocol.
    if payload.get("predicate") or payload.get("unresolved_names") or payload.get("participants"):
        return {}
    if payload.get("expression") != "author_claim":
        return {}
    verbs = set(COMPLETED.findall(payload["text"]))
    if not verbs:
        return {}
    options = {}
    for group in payload["evidence"]:
        if group["stance"] != "supports":
            continue
        for span in group["segments"]:
            text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", span["exact"]).strip()
            if verbs.intersection(ONGOING.findall(text)) and not verbs.intersection(COMPLETED.findall(text)):
                options[f"s{len(options)}"] = {**span, "text":text}
    return options


def review_modality(run, drafts, config, lease):
    from catalog.services.intelligence import _model_artifact

    revised, held, ledger = [], [], []
    bounded = replace(config, max_output_tokens=min(config.max_output_tokens, 96))
    for artifact, payload, trace in drafts:
        options = ongoing_sources(payload)
        if options:
            packet = {"protocol":PROTOCOL, "source":str(artifact.pk), "revision":str(run.document_revision_id),
                      "hash":artifact.output_hash, "draft":payload["text"], "conditions":payload.get("conditions", {}),
                      "options":options}
            schema = {"type":"object", "properties":{"decision":{"type":"string", "enum":["review", *options]}},
                      "required":["decision"], "additionalProperties":False}
            row = {"source_artifact_id":str(artifact.pk), "before":digest(payload), "status":"unresolved"}
            if fits_input(bounded, PROMPT, packet, schema):
                try:
                    receipt = _model_artifact(run, 5, "claim-modality:"+digest(packet), packet, PROMPT, schema, bounded, lease)
                except AIInvalidOutput:
                    pass
                else:
                    row["review_artifact_id"] = str(receipt.pk)
                    source = options.get(receipt.output.get("decision"))
                    if source:
                        payload = deepcopy(payload)
                        payload["text"] = source["text"]
                        row.update(status="restored_original", after=digest(payload),
                                   page=source["page_number"], start=source["start"], end=source["end"])
                        trace = {**trace, "modality_artifact_id":str(receipt.pk)}
            ledger.append(row)
            if row["status"] == "unresolved":
                held.append({**row, "reason":"草稿把正在发生的变化写成已经完成，请核对原句。",
                             "original":{"text":payload["text"]}, "reading_evidence":payload["evidence"]})
                continue
        revised.append((artifact, payload, trace))
    return revised, held, ledger

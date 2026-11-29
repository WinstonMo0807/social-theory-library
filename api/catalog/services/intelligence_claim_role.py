"""Resolve contradictory attribution fields without rewriting the proposed claim."""

from dataclasses import replace
import re

from catalog.services.intelligence_claim_voice import mentions
from catalog.services.intelligence_provider import fits_input
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIInvalidOutput


PROTOCOL = "evidence_recheck_roles_v3"
PROMPT = (
    "只核对此命题的发言者。对照原文原句与 draft。原句不能直接证实整条命题、"
    "人名只是被提及、需要补另一层转引或无法区分时选 review。"
    "author 表示作者自己的判断。reports 表示本文作者转述该人，"
    "interprets 表示本文作者对该人研究所作的概括。选确切的一项。"
)


def contradictory_role(row):
    return ((row["voice"] == "author") != (row["outer"] == "AUTHOR")
            or row["outer"] == "AUTHOR" and row["inner"] != "NONE")


def names_a_speaker(text, name):
    compact = re.sub(r"\s+", "", text)
    # The named person must be the subject of a reporting clause. A mention
    # elsewhere on the page cannot establish who made this particular claim.
    name = re.escape(re.sub(r"\s+", "", name))
    verb = r"(?:认为|指出|主张|提出|所说|所讲|所言)"
    return bool(re.search(name + r"(?:教授|先生|等人)?(?:曾经|曾|就|也)?" + verb, compact)
                or re.search(name + r"[^。！？；，,]{0,30}[，,][他她](?:也|曾|还)?" + verb, compact))


def repair_role(run, config, lease, item, people, segments):
    from catalog.services.intelligence import _model_artifact

    keys = list(dict.fromkeys([item["focus"], *item["cites"]]))
    excerpts = {key: segments[key]["exact"] for key in keys}
    present = {key: name for key, name in people.items() if any(mentions(name, text) for text in excerpts.values())}
    # Multi-level claims need their own attribution evidence. A single choice
    # cannot resolve them, especially where two cited researchers are named.
    if not present or len(present) > 1:
        return None, None
    name = next(iter(present.values()))
    reported = names_a_speaker(item["text"], name) and any(names_a_speaker(text, name) for text in excerpts.values())
    options = {} if reported else {"author": ("author", "AUTHOR")}
    for key in present:
        for mode in ("reports", "interprets"):
            options[f"{mode}:{key}"] = (mode, key)
    packet = {"protocol": PROTOCOL, "revision": str(run.document_revision_id), "draft": item["text"],
              "condition": item["condition"], "sources": excerpts, "people": present,
              "allowed": list(options)}
    schema = {"type": "object", "properties": {"decision": {"type": "string", "enum": ["review", *options]}},
              "required": ["decision"], "additionalProperties": False}
    bounded = replace(config, max_output_tokens=min(config.max_output_tokens, 96))
    if not fits_input(bounded, PROMPT, packet, schema):
        return None, None
    try:
        receipt = _model_artifact(run, 5, "claim-role:" + digest(packet), packet, PROMPT, schema, bounded, lease)
    except AIInvalidOutput:
        return None, None
    decision = receipt.output.get("decision")
    if decision not in options:
        return None, str(receipt.pk)
    mode, speaker = options[decision]
    return {**item, "voice": mode, "outer": speaker, "inner": "NONE"}, str(receipt.pk)

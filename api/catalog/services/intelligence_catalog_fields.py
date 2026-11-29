"""Read cataloguing evidence alongside an already attributed source, without rewriting its claims."""
from collections import defaultdict, deque
from dataclasses import replace
import re

from django.db.models import Q
from rest_framework.exceptions import ValidationError

from catalog import models as m
from .intelligence_provider import fits_input, identity
from .intelligence_sentence_reading import example_label
from .knowledge_sources import digest

PROMPT = ("每行独立，只用本行文字。列出明确提出的研究问题（research_question）、实际使用或讨论的方法（method），以及对理解本段有用的人物、概念、组织等。"
          "每项写所在行的数字编号、类别、原文中连续出现的名称。研究问题和方法写对应的原文短语。"
          "只有原文明说某个理论流派时才选 school。没有相应材料的行可以没有条目。")
FIELDS = ["research_question", "method", *m.Entity.Kind.values]
SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {
    "type": "object", "properties": {"row": {"type": "integer"}, "kind": {"type": "string", "enum": FIELDS},
                                     "term": {"type": "string"}}, "required": ["row", "kind", "term"],
    "additionalProperties": False}}}, "required": ["items"], "additionalProperties": False}


def _data(rows):
    return {"rows": [[i, row.text] for i, row in enumerate(rows, 1)]}


def catalog_packets(rows, config):
    start = 0
    while start < len(rows):
        size = min(24, len(rows)-start)
        while not fits_input(config, PROMPT, _data(rows[start:start+size]), SCHEMA):
            if size == 1:
                raise ValidationError("当前模型无法读完这一句，编目已停在原处。")
            size = max(1, size // 2)
        yield start, rows[start:start+size]
        start += size


def resolve_items(items, rows):
    accepted, held, seen = [], [], set()
    for item in items:
        number, kind, term = item["row"], item["kind"], item["term"].strip()
        if not 1 <= number <= len(rows):
            held.append({"reason": "模型给的编号不在这组原文里。", "item": item})
            continue
        row = rows[number-1]
        letters = list(re.finditer(r"\S", row.text))
        compact = "".join(term.split())
        at = "".join(c[0] for c in letters).find(compact)
        if kind not in FIELDS or not compact or len(compact) > 600 or at < 0:
            held.append({"reason": "这项编目名称无法在所引原句中找到。", "item": item, "source": row.source()})
            continue
        if kind == "person" and example_label(compact, row.text):
            held.append({"reason": "原文把这个说法列为例子，人物身份待核。", "item": item, "source": row.source()})
            continue
        if kind in {"school", "tradition"} and not re.search(
                r"学派|學派|主义|主義|流派|传统|傳統|派别|派別|school|tradition|ism\b", term, re.I):
            held.append({"reason": "这处名称还不能确定为学派或理论传统。", "item": item, "source": row.source()})
            continue
        # Preserve the printed spelling and whitespace even when a PDF inserts line breaks.
        left, right = letters[at].start(), letters[at+len(compact)-1].end()
        key = (number, kind, left, right)
        if key not in seen:
            seen.add(key)
            accepted.append((number-1, kind, row.text[left:right], row.source()))
    return accepted, held


def read_catalog_fields(run, config, lease, rows):
    from .intelligence import _model_artifact
    by_row, receipts, held = defaultdict(list), {}, []
    from ingestion.services.ai_client import AIConfiguration, AIOutputLimit
    # Preserve the exact settings for completed packets and earlier full-budget
    # failures. The artifact reader still checks the data and the wire identity.
    bounded = config
    if isinstance(config, AIConfiguration) and config.max_output_tokens > 2048:
        bounded = replace(config, max_output_tokens=2048)
    previous = set()
    if bounded != config:
        reusable = Q(status__in=["succeeded", "empty"]) | Q(status="failed", error__code="AIOutputLimit")
        previous = set(run.artifacts.filter(reusable, stage=2, unit__startswith="catalog-fields:",
                                           model_identity=identity(config)).values_list("unit", flat=True))
    pending_packets = deque(catalog_packets(rows, config))
    while pending_packets:
        start, batch = pending_packets.popleft()
        data = _data(batch)
        unit = "catalog-fields:" + digest([str(run.document_revision_id), [r.source() for r in batch]])
        use_bound = len(batch) > 1 and bounded != config and unit not in previous
        if use_bound:
            unit = unit.replace("catalog-fields:", "catalog-fields:bounded:", 1)
        # A dense individual sentence gets the full configured budget. For a
        # group the first overlong response only triggers an ordered subdivision.
        try:
            receipt = _model_artifact(run, 2, unit, data, PROMPT, SCHEMA, bounded if use_bound else config, lease)
        except AIOutputLimit:
            if len(batch) > 1:
                middle = len(batch) // 2
                pending_packets.extendleft(((start + middle, batch[middle:]), (start, batch[:middle])))
                continue
            failed = run.artifacts.get(stage=2, unit=unit, status="failed")
            receipts[start] = (str(failed.pk), failed.output_hash)
            held.append({"reason":"这句的编目结果超过了模型输出上限。", "source":batch[0].source(),
                         "source_artifact_id":str(failed.pk)})
            continue
        good, pending = resolve_items(receipt.output["items"], batch)
        for offset in range(len(batch)):
            receipts[start+offset] = (str(receipt.pk), receipt.output_hash)
        for offset, kind, term, source in good:
            by_row[start+offset].append({"kind":kind, "term":term, "source":source})
        held.extend({**issue, "source_artifact_id":str(receipt.pk)} for issue in pending)
    return by_row, receipts, held


def catalog_values(entries):
    questions, methods, entities = [], [], []
    for item in entries:
        kind, term, source = item["kind"], item["term"], item["source"]
        if kind == "research_question":
            questions.append(source["exact"])
        elif kind == "method":
            methods.append(source["exact"])
        else:
            entities.append({"label": term, "kind": kind, "definition": "", "context": source["exact"]})
    return {"questions": list(dict.fromkeys(questions)), "methods": list(dict.fromkeys(methods)), "entities":entities}


def enrich_windows(run, config, lease, analyses):
    from .intelligence import _save_artifact
    from .intelligence_sentence_reading import Sentence
    # This task classifies individual printed sentences. Batching neighbouring windows
    # does not move a label across a source boundary or change a reading window.
    rows, ends = [], []
    for artifact in analyses:
        for r in artifact.input_manifest["ranges"]:
            rows.append(Sentence(r["page_number"], r["start"], r["end"], r["exact"]))
        ends.append(len(rows))
    field_rows, receipts, held = read_catalog_fields(run, config, lease, rows)
    enriched, identifiers, start = [], {}, 0
    for i, (original, end) in enumerate(zip(analyses, ends)):
        entries = [entry for n in range(start, end) for entry in field_rows[n]]
        source_receipts = {**original.input_manifest["source_receipts"], str(original.pk):original.output_hash}
        source_receipts.update(dict(receipts[n] for n in range(start, end)))
        data = {**original.input_manifest, "source_receipts":source_receipts, "catalog_evidence":entries}
        output = {**original.output, **catalog_values(entries)}
        updated = _save_artifact(run, 2, f"window:catalog:{i}", data, output, config=config, lease=lease)
        enriched.append(updated)
        identifiers[str(original.pk)] = str(updated.pk)
        start = end
    return enriched, identifiers, held


def attach_catalog_mentions(analyses, assertions, entity_ids):
    """Connect a draft to a local identity candidate only at a shared source location."""
    by_window = {}
    for artifact in analyses:
        mentions = []
        for item in artifact.input_manifest.get("catalog_evidence", []):
            if item["kind"] in {"method", "research_question"}:
                continue
            raw = {"kind":item["kind"], "label":item["term"], "definition":"", "context":item["source"]["exact"]}
            mentions.append((entity_ids[digest(raw)], item))
        by_window[str(artifact.pk)] = mentions
    for proposal in assertions:
        payload = proposal["payload"]
        segments = [s for e in payload["evidence"] for s in e["segments"]]
        available = defaultdict(set)
        for entity_id, item in by_window.get(proposal["source_artifact_id"], []):
            source = item["source"]
            locations = [(source["start"] + hit.start(), source["start"] + hit.end())
                         for hit in re.finditer(re.escape(item["term"]), source["exact"])]
            if any(s["page_number"] == source["page_number"] and s["start"] <= left and right <= s["end"]
                   for left, right in locations for s in segments):
                available[item["kind"], item["term"]].add(entity_id)
        participants = list(payload.get("participants", []))
        unresolved = []
        for part in payload.get("unresolved_participants", []):
            candidates = available.get(("person", part.get("label")), set())
            if len(candidates) == 1 and part["role"] in {"quoted", "criticized", "claimant"}:
                participants.append({"role":part["role"], "entity_id":{"change_item":next(iter(candidates))}})
            else:
                unresolved.append(part)
        for (kind, term), choices in available.items():
            if kind == "concept" and len(choices) == 1 and term in payload["text"]:
                participants.append({"role":"context", "entity_id":{"change_item":next(iter(choices))}})
        if len(participants) == len(payload.get("participants", [])):
            continue
        retained = {p.get("label") for p in unresolved}
        linked = {p.get("label") for p in payload.get("unresolved_participants", [])} - retained
        payload.update(participants=participants, unresolved_participants=unresolved,
                       unresolved_names=[n for n in payload.get("unresolved_names", []) if n not in linked])
        proposal["dependencies"] = list(dict.fromkeys([*proposal["dependencies"], *(
            p["entity_id"]["change_item"] for p in participants if isinstance(p.get("entity_id"), dict))]))

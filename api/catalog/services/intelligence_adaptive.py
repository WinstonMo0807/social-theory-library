"""Budget whole, ordered source ranges using observed decoder demand."""
import math

from catalog.services.intelligence_provider import fits_input


def decoder_config(config, ranges):
    """Use the full profile ceiling for long ranges, bounded headroom for short ones."""
    from dataclasses import replace
    from catalog.services.intelligence_compact import enabled
    if not enabled(config):
        return config
    characters = sum(row["end"] - row["start"] for row in ranges)
    ceiling = 256 * math.ceil((512 + 10*characters) / 256)
    return replace(config, max_output_tokens=ceiling) if ceiling < config.max_output_tokens else config


def supported_condition_values(claim):
    """Keep non-answers out of substantive conditions; retain their original fields."""
    explicit, missing = {}, {}
    quotes = [e.get("exact", "") for e in claim.get("evidence", [])]
    for key, value in claim.get("conditions", {}).items():
        if value.strip().casefold() in {"", "unknown", "unspecified", "not specified", "未说明", "未提及", "未知"} and not (
                value.strip() and any(value.strip() in quote for quote in quotes)):
            missing[key] = value
        else:
            explicit[key] = value
    return explicit, missing


def cut_statement_context(claim, ranges, pages):
    """Record a literal window-tail claim whose clause continues on the same page."""
    import re

    if not ranges:
        return None
    last = ranges[-1]
    page, end = last["page_number"], last["end"]
    source = pages.get(page, "")
    evidence = claim.get("evidence", [])
    compact = "".join(claim["text"].split()).rstrip("。.")
    if (len(compact) < 6 or not source[end:] or not evidence
            or not all(e["page_number"] == page and e["end"] <= end for e in evidence)
            or not any(e["end"] == end for e in evidence)
            or not "".join(source[last["start"]:end].split()).endswith(compact)):
        return None
    continuation = re.match(r"\s*[\u3400-\u9fff][^。？！!?]{0,196}[。？！!?]?", source[end:])
    if not continuation or not re.search(r"[\u3400-\u9fff]$", compact):
        return None
    return {"reason":"verbatim_claim_at_cut_boundary", "page_number":page, "start":end,
            "end":end+continuation.end(), "exact":continuation.group()}


def output_density(receipts):
    ratios = []
    for usage, data in receipts:
        tokens = (usage.get("tokens") or {}).get("completion_tokens")
        chars = sum(row["end"] - row["start"] for row in data.get("ranges", ()))
        if isinstance(tokens, int) and tokens > 0 and chars > 0:
            ratios.append(tokens / chars)
    if not ratios:
        return 2.5
    ratios.sort()
    return max(1., ratios[math.ceil(len(ratios) * .85) - 1])


def repack(run, entries, locked, config, planning_config):
    from catalog.services import intelligence as runner
    receipts = run.artifacts.filter(stage=2, status__in=["empty", "succeeded"]).order_by("-updated_at")
    density = output_density(receipts.values_list("usage", "input_manifest")[:128])
    target = max(320, min(1600, int(config.max_output_tokens * .65 / density)))
    result, pending = [], None
    for entry in entries:
        if entry["unit"] in locked:
            if pending:
                result.append(pending)
                pending = None
            result.append(entry)
            continue
        if pending and pending["group"] == entry["group"] and pending["chapter_path"] == entry["chapter_path"]:
            rows = pending["ranges"] + entry["ranges"]
            kinds = {row["kind"] for row in rows}
            limit = target if kinds == {"paragraph"} else min(target, 640)
            if (sum(row["end"] - row["start"] for row in rows) <= limit and len(kinds) == 1
                    and fits_input(planning_config, runner.ANALYSIS_PROMPT,
                                   runner.analysis_data(run, entry["chapter_path"], rows), runner.ANALYSIS_SCHEMA, stage=2)):
                pending["ranges"] = rows
                pending["completed_node_ids"].extend(entry["completed_node_ids"])
                continue
        if pending:
            result.append(pending)
        pending = {**entry, "completed_node_ids": list(entry["completed_node_ids"])}
    if pending:
        result.append(pending)
    return result


def output_limit_history(run, entries, config):
    """Learn only from the same decoder, source group and exhausted output budget."""
    from catalog.services.intelligence_provider import identity
    from catalog.services.knowledge_sources import digest

    model = identity(config)
    groups = {entry["unit"]: digest(entry["group"]) for entry in entries}
    history = {}
    failures = run.artifacts.filter(stage=2, error__code="length_replanned").values_list(
        "unit", "input_manifest", "model_identity")
    for key, data, decoder in failures:
        group = groups.get(key.partition(":superseded:")[0])
        rows = data.get("ranges", [])
        expected = {**model, "max_output_tokens": decoder_config(config, rows).max_output_tokens}
        if group and decoder == expected:
            remember_output_limit(history, group, rows)
    return history


def remember_output_limit(history, group, rows):
    if not rows or rows[0].get("kind") not in {"paragraph", "unresolved"}:
        return
    kind = rows[0]["kind"]
    if any(row.get("kind") != kind for row in rows):
        return
    first = kind, rows[0]["page_number"], rows[0]["start"]
    size = sum(row["end"] - row["start"] for row in rows)
    samples = history.setdefault(group, {})
    samples[first] = min(samples.get(first, size), size)


def repeated_output_limit(history, rows):
    if not rows or any(row["kind"] != rows[0]["kind"] for row in rows):
        return False
    sizes = sorted(size for (kind, _, _), size in history.items() if kind == rows[0]["kind"])
    total = sum(row["end"] - row["start"] for row in rows)
    return len(sizes) >= 2 and total >= sizes[1]


def preventive_cut(history, rows):
    """Require two distinct failing starts; never introduce a mid-sentence cut."""
    if len(rows) < 2 or not repeated_output_limit(history, rows):
        return None
    total = sum(row["end"] - row["start"] for row in rows)
    choices = []
    cursor = 0
    for index, row in enumerate(rows[:-1], 1):
        cursor += row["end"] - row["start"]
        text = row["text"].rstrip().rstrip("”’\"'）)]》」』")
        if total / 4 <= cursor <= 3 * total / 4 and text.endswith(("。", "！", "？", ".", "!", "?")):
            choices.append((abs(total / 2 - cursor), index))
    return min(choices)[1] if choices else None


def preventive_ranges(history, rows):
    """Keep exact offsets when one long parser item contains several sentences."""
    if len(rows) != 1:
        cut = preventive_cut(history, rows)
        return (rows[:cut], rows[cut:]) if cut is not None else None
    if not repeated_output_limit(history, rows):
        return None
    import re
    row = rows[0]
    text = row["text"]
    stops = [m.end() for m in re.finditer(r"[。！？!?]+[”’」』]*", text)
             if len(text) / 4 <= m.end() <= 3 * len(text) / 4]
    if not stops:
        return None
    at = min(stops, key=lambda n: abs(len(text) - 2 * n))
    return ([{**row, "text": text[:at], "end": row["start"] + at}],
            [{**row, "text": text[at:], "start": row["start"] + at}])


def boundary_context(plan, index):
    """Retain exact context when a decoder window divides one source sentence."""
    current = plan[index]
    context = []
    for side, step in (("before", -1), ("after", 1)):
        edge = current["ranges"][0 if step < 0 else -1]
        if edge["kind"] != "paragraph":
            continue
        cursor = edge["start"] if step < 0 else edge["end"]
        boundary = cursor
        parts = []
        budget = 128
        for neighbour in range(index + step, -1 if step < 0 else len(plan), step):
            entry = plan[neighbour]
            if entry["group"] != current["group"] or entry["chapter_path"] != current["chapter_path"]:
                break
            ordered = reversed(entry["ranges"]) if step < 0 else entry["ranges"]
            for row in ordered:
                adjacent = row["end"] if step < 0 else row["start"]
                if row["kind"] != "paragraph" or row["page_number"] != edge["page_number"] or adjacent != cursor:
                    budget = 0
                    break
                snippet = row["text"][-budget:] if step < 0 else row["text"][:budget]
                parts.append(snippet)
                cursor += step * len(snippet)
                budget -= len(snippet)
                if not budget:
                    break
            if not budget:
                break
        snippet = "".join(reversed(parts) if step < 0 else parts)
        preceding = snippet if step < 0 else edge["text"]
        if not snippet or preceding.rstrip("”’）)]」』 ").endswith(("。", "！", "？", ".", "!", "?", "\n")):
            continue
        context.append({"side":side, "page_number":edge["page_number"], "start":min(cursor,boundary),
                        "end":max(cursor,boundary), "text":snippet})
    return context

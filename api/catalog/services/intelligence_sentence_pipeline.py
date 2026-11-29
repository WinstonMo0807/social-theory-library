"""Run compact, extractive reading under an ordinary versioned compilation lease."""

from bisect import bisect_right
from dataclasses import replace
from itertools import groupby
from collections import defaultdict
from uuid import uuid5

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .intelligence_claim_check import BROKEN_DATE, _candidate
from .intelligence_reported_lists import quoted_judgments, separable_list_item
from .intelligence_sentence_reading import (
    Sentence,
    VOICE_PROMPT,
    VOICE_PROTOCOL,
    decode,
    packets,
    people_in,
    review_message,
    sentence_rows,
    voice_label,
    voice_packet,
)
from .knowledge_sources import digest


def _page_ranges(text, spans, root):
    """Assign each source character once; overlapping groups must agree."""
    parts = []
    cursor = 0

    def append(end, group):
        nonlocal cursor
        if end <= cursor:
            return
        if parts and parts[-1][2] == group:
            parts[-1] = (parts[-1][0], end, group)
        else:
            parts.append((cursor, end, group))
        cursor = end

    for start, end, group in sorted(spans, key=lambda span: span[:2]):
        if start < cursor:
            for left, right, owner in reversed(parts):
                if right <= start:
                    break
                if left < end and owner != group:
                    raise ValidationError("这个版本有重叠的章节边界，请先核对目录。")
        if text[cursor:start].strip():
            append(start, root)
        append(end, group)
    final_group = parts[-1][2] if parts and not text[cursor:].strip() else root
    append(len(text), final_group)
    return parts


def _chapter_runs(run, nodes):
    from .intelligence import chapter_paths

    parents = {str(n.parent_id) for n in nodes if n.parent_id}
    _, groups = chapter_paths(run.structure, parents, include_groups=True)
    root = {
        "node_id": str(run.structure_id),
        "kind": "document",
        "title": run.work.title,
    }
    first, last = (
        run.scope.get("start", 1),
        run.scope.get("end", run.document_revision.asset.page_count),
    )
    pages = list(
        run.document_revision.page_snapshots.filter(
            page_number__range=(first, last)
        ).order_by("page_number")
    )
    ranges = {}
    for node in nodes:
        for seg in node.segments.all():
            pg = seg.page
            if first <= pg.page_number <= last:
                if (
                    not 0 <= seg.start < seg.end <= len(pg.text)
                    or digest(pg.text[seg.start : seg.end]) != seg.content_hash
                ):
                    raise ValidationError("章节对应的原文已变化，请重新核对这个版本。")
                ranges.setdefault(pg.page_number, []).append(
                    (seg.start, seg.end, groups.get(str(node.parent_id), root))
                )
    for pg in pages:
        if digest(pg.text) != pg.content_hash:
            raise ValidationError("这页原文与保存的版本不一致。")

    # Change groups only at actual leaf boundaries. Never transfer a voice over a chapter change.
    def pieces():
        for pg in pages:
            for lo, hi, group in _page_ranges(
                pg.text, ranges.get(pg.page_number, []), root
            ):
                for row in sentence_rows([(pg.page_number, pg.text[lo:hi])]):
                    yield (
                        group,
                        Sentence(row.page, lo + row.start, lo + row.end, row.text),
                    )

    for group, members in groupby(pieces(), key=lambda item: item[0]):
        yield group, [r for _, r in members]


def fitted_packets(rows, names, authors, config):
    """Keep each sentence and role choice intact when enforcing the actual transport budget."""
    from .intelligence_provider import fits_input

    def fit(start, end):
        data, schema = voice_packet(rows, names, start, end, authors)
        if fits_input(config, VOICE_PROMPT, data, schema):
            yield start, end, data, schema
        elif end - start > 1:
            middle = (start + end) // 2
            yield from fit(start, middle)
            yield from fit(middle, end)
        else:
            raise ValidationError("当前模型的输入预算不足以核对完整原句。")

    for first, last in packets(rows):
        yield from fit(first, last)


def _draft(claim, rows, revision, *, printed_lines=None):
    main = claim["sentences"]
    context = claim["attribution_evidence"]
    segments = {str(k): rows[k].source() for k in [*main, *context]}
    focus = str(main[0])
    frames = [
        {
            "speaker": "AUTHOR",
            "parent": 0,
            "mode": "paraphrase" if claim["speakers"] else "author_analysis",
            "stance": "uncommitted",
            "cite": focus,
        }
    ]
    for i, (name, key) in enumerate(zip(claim["speakers"], context), 1):
        frames.append(
            {
                "speaker": name,
                "parent": i,
                "mode": "paraphrase",
                "stance": "uncommitted",
                "cite": str(key),
            }
        )
    text = "".join(rows[k].text for k in main).strip()
    printed_dates = []
    if printed_lines:
        from .intelligence_image_witness import recover_printed_dates

        parts = []
        for k in main:
            fragment, observations = recover_printed_dates(
                rows[k], printed_lines.get(rows[k].page, ())
            )
            parts.append(fragment)
            printed_dates.extend(observations)
        text = "".join(parts).strip()
    if len(text) > 4000 or len(segments) > 48:
        raise ValidationError("连续论述较长，须分辨其中的独立主张。")
    decision = {
        "text": text,
        "focus": focus,
        "cites": list(map(str, main)),
        "frames": frames,
        "qualifiers": [],
    }
    payload = _candidate(
        decision, segments, {focus}, {}, revision, printed_dates=printed_dates
    )
    if printed_dates:
        page_ids = "、".join(str(n) for n in sorted({r["page"] for r in printed_dates}))
        payload["conditions"]["source_note"] = (
            f"年代由两种读图程序在 PDF 第 {page_ids} 页核对。引文保留原文字层的写法。"
        )
    return payload


def read_revision(run, config, lease, *, catalog_fields=False):
    from .intelligence import (
        _execution_protocol,
        _model_artifact,
        _save_artifact,
        _update_progress,
        chapter_paths,
        prepare,
    )
    from .intelligence_provider import identity

    if not config.enabled or _execution_protocol(run) != "provider_local_prepared_v1":
        raise ValidationError("逐句编纂需要可用的本机模型。")
    nodes = prepare(run, lease)
    authors = list(
        run.edition.contributions.filter(role="author").values_list(
            "person__preferred_name", flat=True
        )
    )
    from . import intelligence_source_context as discourse
    from .intelligence_sentence_reading import clean_text

    headings = {
        clean_text(t)
        for t in run.structure.nodes.filter(
            kind__in=["chapter", "section", "document"]
        ).values_list("title", flat=True)
        if t
    }
    protocol = run.scope.get("claim_reading", VOICE_PROTOCOL)
    from .intelligence_image_witness import review_locations

    visual = review_locations(run) if protocol in discourse.CONTEXT_PROTOCOLS else []
    by_page = {}
    printed_lines = {}
    for witness in visual:
        if run.scope.get("resolve_print_dates"):
            printed_lines.setdefault(witness["page"], []).append(witness)
        if witness["ocr_confidence"] >= 0.8:
            by_page.setdefault(witness["page"], []).append(witness)
    review_config = config
    if profile := run.scope.get("claim_review_profile"):
        from .intelligence_provider import configuration

        review_config = configuration(profile)
        if (
            not review_config.enabled
            or review_config.profile_key != profile
            or review_config.provider != "ollama"
            or review_config.public_endpoint
        ):
            raise ValidationError("请选择已配置的本机 Ollama 复读模型。")
        review_config = replace(
            review_config,
            reasoning={**(review_config.reasoning or {}), "resident_only": True},
        )
    bounded = replace(config, max_output_tokens=min(config.max_output_tokens, 500))
    _update_progress(
        run,
        lease,
        status="running",
        started_at=run.started_at or timezone.now(),
        model_identity=identity(config),
    )
    analyses, proposals, held, groups = [], [], [], []
    chars = 0
    paths = {}
    for group, rows in _chapter_runs(run, nodes):
        names, labels, starts, receipts = people_in(rows), [], [], []

        for start, end, data, schema in fitted_packets(rows, names, authors, bounded):
            unit = "sentence-roles:" + digest(
                [
                    VOICE_PROTOCOL,
                    str(run.document_revision_id),
                    rows[start].source(),
                    rows[end - 1].source(),
                    data,
                ]
            )
            rec = _model_artifact(
                run, 2, unit, data, VOICE_PROMPT, schema, bounded, lease
            )
            if set(rec.output) != set(schema["required"]):
                raise ValidationError("逐句阅读记录缺少标记。")
            starts.append(start)
            receipts.append(rec)
            for key in schema["required"]:
                value = rec.output[key]
                if value not in schema["properties"][key]["enum"]:
                    raise ValidationError("模型返回了本句以外的发言者。")
                labels.append(voice_label(value))

        claims, uncertain = decode(rows, labels)
        for row in uncertain:
            held.append({**row, "source": rows[row["sentence"]].source()})
        candidates = []
        for claim in claims:
            position = claim["sentences"][0]
            try:
                payload = _draft(
                    claim, rows, run.document_revision_id, printed_lines=printed_lines
                )
            except ValidationError as error:
                held.append(
                    {
                        "reason": review_message(error),
                        "source": [rows[k].source() for k in claim["sentences"]],
                    }
                )
                main = claim["sentences"]
                # Keep an independently numbered conclusion when a later example has an unreadable date.
                # The complete passage, including its limits, remains in review above.
                if not (protocol == discourse.PROTOCOL and separable_list_item(rows, claim)
                        and any(BROKEN_DATE.search(rows[n].text) for n in main[1:])):
                    continue
                try:
                    payload = _draft({**claim, "sentences": [position]}, rows, run.document_revision_id,
                                     printed_lines=printed_lines)
                except ValidationError:
                    continue
            if protocol in discourse.CONTEXT_PROTOCOLS:
                if discourse.possible_heading(payload["text"], headings):
                    held.append(
                        {
                            "source": rows[position].source(),
                            "reason": "题头、署名或短句，需要结合正文才能当作论点。",
                        }
                    )
                    continue
                discourse.surrounding(payload, rows, position)
            candidates.append(
                (position, payload, receipts[bisect_right(starts, position) - 1])
            )
        if protocol in discourse.CONTEXT_PROTOCOLS:
            unlinked = (
                {r["sentence"] for r in uncertain if r.get("label") == "+"}
                if not claims
                else set()
            )
            for targets in discourse.candidates(
                rows, names, by_page, unlinked=unlinked
            ):
                extra, issues = discourse.review(
                    run,
                    review_config,
                    lease,
                    rows,
                    names,
                    authors,
                    targets,
                    by_page,
                    primary=config if review_config is not config else None,
                )
                held.extend(issues)
                candidates.extend(extra)
        paired_readings = {}
        if run.scope.get("complete_source_lists"):
            from .intelligence_reported_lists import interpreted_list

            for pos, payload, receipt in candidates:
                resolved = interpreted_list(
                    rows, pos, payload, run.document_revision_id
                )
                if resolved:
                    paired_readings.setdefault(pos, {})[digest(resolved)] = (
                        resolved,
                        receipt,
                    )
        confirmed = {
            pos: next(iter(alternatives.values()))
            for pos, alternatives in paired_readings.items()
            if len(alternatives) == 1
        }
        candidates.extend(
            (pos, payload, receipt) for pos, (payload, receipt) in confirmed.items()
        )
        mapped = [[] for _ in starts]
        window_proposals = [[] for _ in starts]
        source_receipts = [{str(rec.pk): rec.output_hash} for rec in receipts]
        by_focus = {}
        for position, payload, receipt in candidates:
            voices = tuple(
                frame["reason"] for frame in payload["social_context"]["attributions"]
            )
            by_focus.setdefault(position, set()).add(voices)
        winners = {}
        if protocol == discourse.PROTOCOL:
            for pos, choices in by_focus.items():
                if len(choices) < 2:
                    continue
                anchored = [
                    voice
                    for voice in choices
                    if discourse.explicit_speaker(rows[pos].text, voice)
                ]
                if len(anchored) == 1:
                    winners[pos] = anchored[0]
        for pos, (payload, _) in confirmed.items():
            winners[pos] = tuple(
                f["reason"] for f in payload["social_context"]["attributions"]
            )
        # Store the outer argument and the inner quotation as separate statements.
        # Only proposals about that exact focus are replaced. Other passages keep their voices.
        layered = {}
        if protocol == discourse.PROTOCOL:
            readings = defaultdict(list)
            for pos, p, rec in candidates:
                readings[pos].append((p["social_context"]["attributions"], rec))
            for pos, values in readings.items():
                try:
                    clauses = quoted_judgments(rows[pos], [frames for frames, _ in values], run.document_revision_id)
                except ValidationError:
                    continue
                if clauses:
                    named = {f["reason"] for f in clauses[1]["social_context"]["attributions"][1:]}
                    receipt = next(rec for frames, rec in values if any(f["reason"] in named for f in frames[1:]))
                    layered[pos] = [(pos, clause, receipt) for clause in clauses]
        if layered:
            candidates = [item for item in candidates if item[0] not in layered]
            candidates.extend(item for clauses in layered.values() for item in clauses)
        if run.scope.get("complete_source_lists") and protocol == discourse.PROTOCOL:
            from .intelligence_reported_lists import author_lists

            for position, payload, receipt, contributing in author_lists(rows, list(candidates), run.document_revision_id):
                candidates.append((position, payload, receipt))
                batch = bisect_right(starts, position) - 1
                source_receipts[batch].update({str(r.pk): r.output_hash for r in contributing})
        fingerprints = set()
        for position, payload, receipt in candidates:
            voice = tuple(
                frame["reason"] for frame in payload["social_context"]["attributions"]
            )
            if (
                protocol in discourse.CONTEXT_PROTOCOLS
                and position not in layered
                and len(by_focus[position]) > 1
                and winners.get(position) != voice
            ):
                held.append(
                    {
                        "reason": "两遍阅读对这句的发言者判断不同。",
                        "source": rows[position].source(),
                        "candidate": payload,
                        "source_artifact_id": str(receipt.pk),
                    }
                )
                continue
            if protocol == discourse.PROTOCOL:
                payload = discourse.reported_clause(
                    payload, rows[position], run.document_revision_id
                )
                discourse.surrounding(payload, rows, position)
            fingerprint = digest(payload)
            if fingerprint in fingerprints:
                continue
            fingerprints.add(fingerprint)
            proposals.append(
                {
                    "kind": "assertion",
                    "id": str(uuid5(run.pk, "assertion:" + fingerprint)),
                    "source_artifact_id": str(receipt.pk),
                    "payload": payload,
                    "dependencies": [],
                }
            )
            i = bisect_right(starts, position) - 1
            window_proposals[i].append(proposals[-1])
            source_receipts[i][str(receipt.pk)] = receipt.output_hash
            mapped[i].append(
                {
                    "text": payload["text"],
                    "claimant": payload["social_context"]["attributions"][-1]["reason"],
                    "expression": payload["expression"],
                    "evidence": [
                        {**s, "stance": e["stance"]}
                        for e in payload["evidence"]
                        for s in e["segments"]
                    ],
                }
            )
        node_id = group["node_id"]
        if node_id not in paths:
            if group["kind"] == "document" and node_id == str(run.structure_id):
                paths[node_id] = [run.work.title]
            else:
                paths.update(chapter_paths(run.structure, [node_id]))
        for i, (start, end) in enumerate(zip(starts, [*starts[1:], len(rows)])):
            unit = f"window:{len(analyses)}"
            local_review = sum(start <= r["sentence"] < end for r in uncertain)
            result = {
                "summary": "",
                "questions": [],
                "methods": [],
                "entities": [],
                "assertions": mapped[i],
                "limitations": [f"{local_review} 处发言或承接还需核对。"]
                if local_review
                else [],
            }
            data = {
                "protocol": protocol,
                "revision": str(run.document_revision_id),
                "chapter_path": paths[node_id],
                "source_receipts": source_receipts[i],
                "model_receipt": str(receipts[i].pk),
                "model_output_hash": receipts[i].output_hash,
                "ranges": [r.source() for r in rows[start:end]],
            }
            if printed_lines:
                certified = {}
                for row in rows[start:end]:
                    for witness in discourse.image_matches(row, printed_lines):
                        if witness.get("readers_agree"):
                            key = (
                                row.page,
                                witness["source_start"],
                                witness["source_end"],
                                witness["reading"],
                            )
                            certified[key] = witness
                data["printed_dates"] = list(certified.values())
            analyses.append(
                _save_artifact(run, 2, unit, data, result, config=config, lease=lease)
            )
            for proposal in window_proposals[i]:
                proposal["source_artifact_id"] = str(analyses[-1].pk)
            groups.append(group)
        chars += sum(len(r.text) for r in rows)
    if protocol in discourse.CONTEXT_PROTOCOLS:
        if visual:
            # Corrections stay attached to the original page. Publishing corrected text requires a new revision.
            for row in visual:
                if (
                    not run.scope.get("start", 1)
                    <= row["page"]
                    <= run.scope.get("end", run.document_revision.asset.page_count)
                ):
                    continue
                held.append(
                    {
                        "reason": (
                            "两种读图程序读到同一年代，可打开原页核对。"
                            if row.get("readers_agree")
                            else "可在 PDF 图像上核对这个年代。"
                        ),
                        "image_reading": row,
                        "source": {
                            "page_number": row["page"],
                            "start": row["source_start"],
                            "end": row["source_end"],
                            "exact": row["source_exact"],
                        },
                    }
                )
    if not analyses:
        raise ValidationError("选定版本没有可核对的正文。")
    # This opt-in extracts attributed statements. Entity, method and concept review still belongs to the editor.
    if catalog_fields:
        from .intelligence_catalog_fields import enrich_windows
        analyses, enriched_ids, issues = enrich_windows(run, config, lease, analyses)
        for proposal in proposals:
            proposal["source_artifact_id"] = enriched_ids[proposal["source_artifact_id"]]
        held.extend(issues)
    else:
        held.append({"reason": "本轮仅生成带出处的陈述。实体、方法和概念用法仍需编纂。"})
    run.coverage.update(
        window_groups=groups,
        window_units=[r.unit for r in analyses],
        completed_windows=len(analyses),
        total_windows=len(analyses),
        read_nodes=len(nodes),
        read_characters=chars,
        claim_reading=protocol,
        analysis_complete=False,
    )
    _update_progress(run, lease, coverage=run.coverage)
    return analyses, proposals, held

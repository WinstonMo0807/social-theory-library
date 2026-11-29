"""Human evaluation package and adjudication import for social-science claims."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from django.db import transaction
from django.contrib.auth import get_user_model

from catalog import models as m
from catalog.services.claim_benchmark import claim_benchmark_gold_summary
from catalog.services.discovery_projection import active_generation
from catalog.services.discovery_projection import validate_discovery_results
from catalog.services.discovery_sessions import _deduplicate
from catalog.services.retrieval.search import retrieve_channel


SCHEMA = "stl.social_science_human_evaluation.v1"
MAX_CANDIDATES_PER_QUERY = 20
DISCOVERY_ACCESS = ["public", "inherit"]


def _evidence_segments(row, spans):
    """Bind each displayed piece to an exact interval of a live evidence anchor."""
    start, end, text = row["start_offset"], row["end_offset"], row["text"]
    intervals = []
    for span in spans:
        left, right = max(start, span.start_offset), min(end, span.end_offset)
        if left >= right or span.original_text[left-span.start_offset:right-span.start_offset] != text[left-start:right-start]:
            continue
        intervals.append((left, right, str(span.pk)))
    cursor, result, gaps = start, [], []
    for left, right, identifier in sorted(intervals, key=lambda x:(x[0],-x[1],x[2])):
        if right <= cursor:
            continue
        if left > cursor:
            gaps.append([cursor,left])
        left = max(cursor,left)
        result.append({"evidence_span_id":identifier, "start_offset":left, "end_offset":right})
        cursor = right
    if cursor < end:
        gaps.append([cursor,end])
    return result, gaps


def _latest_completed_run(evaluation_set):
    return evaluation_set.runs.filter(status="completed").select_related("index_version").order_by("-created_at").first()


def _candidate_rows(query, run=None, *, access_statuses=DISCOVERY_ACCESS):
    run = run or _latest_completed_run(query.evaluation_set)
    if not run:
        return []
    results = run.results.filter(query=query).order_by("rank")
    ranks = {}
    for result in results:
        for external in ((result.metadata or {}).get("search_result_id"), result.retrieved_document_id):
            try:
                document_id = str(UUID(str(external)))
            except ValueError:
                continue
            ranks.setdefault(document_id, result.rank)
            break
    rows = [{"id": key} for key in ranks]
    return _export_candidates(query, run.index_version, rows, access_statuses, ranks=ranks)


def _candidate_rows_from_generation(query, generation, *, access_statuses=DISCOVERY_ACCESS, diagnostics=None):
    """Build an unlabelled evidence pool from one pinned Discovery generation.

    This path deliberately avoids SearchEvaluationRun because that model
    requires relevance judgments before it can calculate metrics.  The output
    is a review pack only.  It never creates machine gold or a benchmark run.
    """
    result = retrieve_channel(query.query_text, "passages", query.filters or {}, access_statuses,
                              limit=100, request_context={"generation":generation})
    if diagnostics is not None:
        diagnostics.update(pipeline="retrieve_channel", warnings=result.get("warnings", []),
                           retrieval=result.get("retrieval", {}), coverage=result.get("coverage", {}))
    return _export_candidates(query, generation, result.get("rows", []), access_statuses)


def _export_candidates(query, generation, rows, access_statuses, *, ranks=None):
    from catalog.discovery_index_models import DiscoveryDocument

    verified = validate_discovery_results("passages", rows, access_statuses, filters=query.filters or {})
    ordered = _deduplicate(verified)
    from catalog.services.retrieval.section_recall import rebind_section_references
    rebind_section_references(ordered, rows)
    documents = DiscoveryDocument.objects.filter(generation=generation, channel="passages",
        pk__in=[row["id"] for row in ordered], access_status__in=access_statuses).in_bulk()
    from collections import defaultdict
    from django.db.models import Q

    pages = defaultdict(set)
    for row in ordered:
        document = documents.get(UUID(str(row["id"])))
        if document and document.document_revision_id:
            pages[document.document_revision_id].add(row["pdf_page"])
    if not pages:
        return []
    page_filter = Q()
    for revision, numbers in pages.items():
        page_filter |= Q(document_revision_id=revision, page_number__in=numbers)
    by_page = defaultdict(list)
    for span in m.EvidenceSpan.objects.filter(page_filter, is_stale=False, document_revision__is_active=True):
        by_page[span.document_revision_id, span.page_number].append(span)
    candidates, seen = [], set()
    for rank, row in enumerate(ordered, 1):
        document = documents.get(UUID(str(row["id"])))
        if document is None:
            continue
        start, end = row["start_offset"], row["end_offset"]
        location = (document.document_revision_id, row["pdf_page"], start, end)
        if location in seen:
            continue
        segments, gaps = _evidence_segments(row, by_page[location[:2]])
        if not segments:
            continue
        seen.add(location)
        primary = max(segments, key=lambda seg:seg["end_offset"]-seg["start_offset"])
        left, right = primary["start_offset"], primary["end_offset"]
        candidates.append({
            **primary, "document_revision_id": str(document.document_revision_id),
            "work_id": str(row["work_id"]), "work_title": row["title"],
            "chapter_path": row.get("chapter_path") or [], "section_title": row.get("section_title") or "",
            **({"observed_section":row["observed_section"], "source_outline_path":row.get("source_outline_path", row.get("chapter_path") or [])}
               if row.get("observed_section") else {}),
            "page": row["pdf_page"], "printed_page_label": row.get("printed_page_label") or "",
            "text": row["text"][left-start:min(right,left+1600)-start], "text_truncated": right-left > 1600,
            "excerpt_end_offset": min(right, left+1600),
            "retrieved_passage": {"id":row["id"], "start_offset":start, "end_offset":end,
                "text":row["text"][:1600], "text_truncated":end-start>1600,
                "evidence_segments":segments, "unanchored_ranges":gaps},
            "retrieval_rank": ranks[row["id"]] if ranks is not None else rank,
            "source_revision": row.get("source_revision") or "", "retrieval_generation_id": str(generation.pk),
        })
        if len(candidates) == MAX_CANDIDATES_PER_QUERY:
            break
    return candidates


def review_scope(reviewer):
    if reviewer is None:
        return DISCOVERY_ACCESS
    from catalog.services.knowledge_core import require_editor
    from catalog.services.semantic_search import viewer_access_statuses
    from common.capabilities import Capability, has_capability
    require_editor(reviewer)
    return viewer_access_statuses(authenticated=True, staff=has_capability(reviewer,Capability.VIEW_EVIDENCE))


def build_human_evaluation_pack(*, evaluation_set_id, index_version_id=None, limit=0, reviewer=None):
    evaluation_set = m.SearchEvaluationSet.objects.get(pk=evaluation_set_id)
    latest_run = _latest_completed_run(evaluation_set)
    generation = None
    if index_version_id:
        try:
            generation = m.SemanticIndexVersion.discovery_objects.filter(
                pk=UUID(str(index_version_id))
            ).first()
        except (ValueError, TypeError):
            generation = None
        generation = generation or m.SemanticIndexVersion.discovery_objects.filter(
            uid=str(index_version_id)
        ).first()
        if generation is None:
            raise ValueError("指定的 Discovery 索引代次不存在。")
        if generation.status not in {"building", "ready", "active"}:
            raise ValueError("人工评测包只能使用 building、ready 或 active 的候选索引代次。")
    elif latest_run is None:
        generation = active_generation()
    if latest_run and generation and latest_run.index_version_id != generation.pk:
        latest_run = None
    if reviewer and latest_run:
        generation = generation or latest_run.index_version
        latest_run = None
    access_statuses = review_scope(reviewer)
    queries = evaluation_set.queries.order_by("order", "created_at")
    if limit:
        queries = queries[:limit]
    rows = []
    for query in queries:
        diagnostics = {"pipeline":"completed_evaluation_run" if latest_run else "no_generation"}
        candidates = (
            _candidate_rows(query, latest_run, access_statuses=access_statuses)
            if latest_run
            else _candidate_rows_from_generation(query, generation, access_statuses=access_statuses, diagnostics=diagnostics)
            if generation
            else []
        )
        rows.append(
            {
                "query_id": str(query.pk),
                "query": query.query_text,
                "filters": query.filters,
                "candidates": candidates,
                "retrieval_diagnostics":diagnostics,
                "annotation_template": [
                    {
                        "query_id": str(query.pk),
                        "evidence_span_id": identifier,
                        "reviewer_a": None,
                        "reviewer_b": None,
                        "adjudication": None,
                    }
                    for identifier in dict.fromkeys(seg["evidence_span_id"] for candidate in candidates
                        for seg in candidate["retrieved_passage"]["evidence_segments"])
                ],
            }
        )
    generation = latest_run.index_version if latest_run else generation
    return {
        "schema": SCHEMA,
        "review_scope": {"audience":"editorial" if reviewer else "public", "access_statuses":list(access_statuses)},
        "evaluation_set": {"id": str(evaluation_set.pk), "name": evaluation_set.name},
        "generation": {
            "id": str(generation.pk),
            "uid": generation.uid,
            "status": generation.status,
            "candidate_index_incomplete": generation.status == "building",
        } if generation else None,
        "gold_summary": claim_benchmark_gold_summary(evaluation_set_id=evaluation_set.pk),
        "human_policy": {
            "reviewer_count": 2,
            "requires_locator_verification": True,
            "requires_adjudication": True,
            "machine_labels_are_not_gold": True,
            "candidate_only_when_no_completed_run": latest_run is None,
        },
        "queries": rows,
        "candidate_count": sum(len(row["candidates"]) for row in rows),
    }


def _label(label: Any, *, field: str):
    if not isinstance(label, dict):
        raise ValueError(f"{field} 必须是对象。")
    relation_values = {value for value, _ in m.ClaimBenchmarkJudgment.Relation.choices}
    attribution_values = {value for value, _ in m.ClaimBenchmarkJudgment.Attribution.choices}
    relation = label.get("expected_relation")
    attribution = label.get("expected_attribution", "uncertain")
    relevance = label.get("relevance")
    if relation not in relation_values or attribution not in attribution_values:
        raise ValueError(f"{field} 的关系或归属无效。")
    if type(relevance) is not int or not 0 <= relevance <= 3:
        raise ValueError(f"{field} 的 relevance 必须是0至3。")
    if type(label.get("locator_verified")) is not bool:
        raise ValueError(f"{field} 必须明确 locator_verified。")
    return {
        "expected_relation": relation,
        "expected_attribution": attribution,
        "relevance": relevance,
        "locator_verified": label["locator_verified"],
        "notes": str(label.get("notes") or "")[:5000],
    }


@transaction.atomic
def import_adjudications(path, actor):
    """Persist two reviewer annotations and one final gold judgment per row."""

    if not actor or not actor.is_active:
        raise ValueError("仲裁账户不可用。")
    records = []
    for line_number, line in enumerate(Path(path).read_text("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"第{line_number}行不是合法JSON。") from exc
    imported = 0
    disagreements = 0
    for row in records:
        query = m.SearchEvaluationQuery.objects.select_related("evaluation_set").get(pk=row["query_id"])
        span = m.EvidenceSpan.objects.select_related("document_revision__asset__edition__work").get(pk=row["evidence_span_id"])
        if span.is_stale or not span.document_revision.is_active:
            raise ValueError("不能把失效或旧版本证据写入人工评测。")
        labels = []
        reviewer_ids = set()
        for key in ("reviewer_a", "reviewer_b"):
            value = row.get(key) or {}
            reviewer_id = value.get("reviewer_id")
            if not reviewer_id or reviewer_id in reviewer_ids:
                raise ValueError("两位评审必须是不同的明确账户。")
            reviewer_ids.add(reviewer_id)
            reviewer = get_user_model().objects.filter(pk=reviewer_id, is_active=True).first()
            if reviewer is None:
                raise ValueError("评审账户不存在或未启用。")
            label = _label(value, field=key)
            m.ClaimBenchmarkAnnotation.objects.update_or_create(
                query=query,
                evidence_span=span,
                reviewer=reviewer,
                defaults={**label, "status": m.ClaimBenchmarkAnnotation.Status.SUBMITTED},
            )
            labels.append(label)
        agreement_fields = ("expected_relation", "expected_attribution", "relevance", "locator_verified")
        agreement = all(labels[0][field] == labels[1][field] for field in agreement_fields)
        disagreements += int(not agreement)
        final = _label(row.get("adjudication"), field="adjudication")
        m.ClaimBenchmarkJudgment.objects.update_or_create(
            query=query,
            evidence_span=span,
            defaults={**final, "created_by": actor},
        )
        imported += 1
    return {"schema": SCHEMA, "imported": imported, "disagreements": disagreements, "adjudicated": imported}

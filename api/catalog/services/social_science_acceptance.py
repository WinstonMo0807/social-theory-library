"""Read-only completion gates for the social-science intelligence pipeline.

The report deliberately keeps source readiness, algorithm implementation,
runtime readiness, semantic production and human evaluation separate.  A
successful HTTP probe or a non-empty index cannot promote a candidate to a
completed social-science corpus.
"""

from __future__ import annotations

from collections import Counter
import re
from typing import Any
from uuid import UUID

from django.db.models import Count, Q

from catalog import models as m
from catalog.services.claim_benchmark import claim_benchmark_gold_summary
from catalog.services.cross_document_graph import build_cross_document_candidate_graph
from catalog.services.discovery_projection import active_generation


SCHEMA = "stl.social_science_acceptance.v1"


def _published_editions():
    return m.Edition.objects.filter(state="published").select_related(
        "work", "active_catalog_revision__document_revision", "active_catalog_revision__reader_asset"
    )


def _structure_status(revisions) -> Counter:
    statuses = Counter()
    from catalog.services.knowledge_sources import current_structure
    for revision in m.DocumentRevision.objects.filter(pk__in=revisions):
        structure = current_structure(revision)
        if structure is None:
            statuses["structure_missing"] += 1
        elif (structure.coverage or {}).get("structure_status") == "mapped":
            statuses["ready"] += 1
        else:
            statuses["needs_structure_review"] += 1
    return statuses


def _index_gate(revisions, generation=None):
    generation = generation or active_generation()
    if generation is None:
        return {
            "ready": False,
            "generation_id": None,
            "generation_uid": None,
            "document_count": 0,
            "revision_count": 0,
            "vector_ready_count": 0,
            "keyword_ready_count": 0,
        }
    documents = m.DiscoveryDocument.objects.filter(
        generation=generation,
        channel="passages",
        document_revision_id__in=revisions,
    )
    from catalog.services.discovery_sources import iter_source_headers
    from catalog.services.knowledge_sources import current_structure

    all_rows = documents.count()
    states = {s.source_id:s for s in m.DiscoverySourceState.objects.filter(generation=generation, source_type="edition").select_related("job")}
    expected, current_filter = {}, Q(pk__in=[])
    for edition, header in iter_source_headers("edition"):
        revision = edition.active_catalog_revision.document_revision
        if revision.pk not in revisions:
            continue
        predicate = Q(source_type="edition", source_id=edition.pk, document_revision_id=revision.pk,
                      source_revision=header["source_revision"], access_status=header["access_status"])
        if generation.config_snapshot.get("native_manifest"):
            structure = current_structure(revision)
            if not structure:
                continue
            layout = generation.config_snapshot.get("source_projection_version",2)
            predicate &= Q(payload__structure_id=str(structure.pk), payload__context_version=1,
                           payload__projection_layout=f"logical-node-v{layout}")
        current_filter |= predicate
        state = states.get(edition.pk)
        owner_current = not generation.config_snapshot.get("native_manifest") or (
            state and state.job_id and state.job.status == "succeeded" and
            state.job.stats.get("structure_id") == str(structure.pk))
        if (owner_current and state and state.indexed_at and not state.error and state.source_revision == header["source_revision"]
                and state.document_revision_id == revision.pk and state.catalog_revision_id == edition.active_catalog_revision_id
                and state.indexed_text_checksum == revision.text_checksum and state.indexed_access_status == header["access_status"]
                and state.expected_count > 0 and state.expected_count == state.completed_count):
            expected[revision.pk] = state.expected_count
    groups = list(documents.filter(current_filter).values("document_revision_id").annotate(
        n=Count("pk"), kw=Count("pk",filter=Q(keyword_ready=True)), vec=Count("pk",filter=Q(vector_ready=True))))
    revision_count, document_count = len(groups), sum(row["n"] for row in groups)
    keyword_count, vector_count = sum(row["kw"] for row in groups), sum(row["vec"] for row in groups)
    verified = sum(row["kw"] == row["vec"] == row["n"] == expected.get(row["document_revision_id"]) for row in groups)
    return {
        "ready": bool(document_count and verified == len(set(revisions)) and generation.status in {"ready","active"}
                      and generation.validation_details.get("all_current_sources_complete")),
        "verified_revision_count":verified, "other_source_or_layout_rows":all_rows-document_count,
        "generation_id": str(generation.pk),
        "generation_uid": generation.uid,
        "generation_status": generation.status,
        "document_count": document_count,
        "revision_count": revision_count,
        "vector_ready_count": vector_count,
        "keyword_ready_count": keyword_count,
    }


def _curation_gate(revisions):
    from .intelligence import is_whole_book_scope
    from .knowledge_sources import current_structure
    revision_set = set(revisions)
    latest_by_revision = {}
    # The optimistic command version increments within a run. It cannot
    # establish which of two different runs a subscription owns.
    subscriptions = m.KnowledgeCompilation.objects.filter(enabled=True, scope__mode="whole",
        edition__active_catalog_revision__document_revision_id__in=revision_set).select_related(
            "edition__active_catalog_revision", "latest_run__document_revision__asset")
    subscribed = set()
    for subscription in subscriptions:
        revision_id = subscription.edition.active_catalog_revision.document_revision_id
        subscribed.add(revision_id)
        run = subscription.latest_run
        if (run and run.document_revision_id == revision_id and run.edition_id == subscription.edition_id
                and is_whole_book_scope(run.scope, run.document_revision.asset.page_count)):
            latest_by_revision[revision_id] = run
    unowned = revision_set - subscribed
    standalone = m.CurationRun.objects.filter(document_revision_id__in=unowned, scope__mode="whole"
        ).exclude(scope__has_key="compilation_id").select_related("document_revision__asset").order_by("-created_at", "-pk")
    for run in standalone:
        if run.document_revision_id not in latest_by_revision and is_whole_book_scope(run.scope, run.document_revision.asset.page_count):
            latest_by_revision[run.document_revision_id] = run
    latest_runs = list(latest_by_revision.values())
    statuses = Counter(run.status for run in latest_runs)
    succeeded_revision_count = 0
    for run in latest_runs:
        if run.status == "succeeded" and run.structure_id:
            current = current_structure(run.document_revision)
            if current and current.pk == run.structure_id:
                succeeded_revision_count += 1
    complete = bool(revision_set) and succeeded_revision_count == len(revision_set)
    latest_run_ids = [run.pk for run in latest_runs]
    return {
        "ready": complete,
        "run_count": len(latest_runs),
        "succeeded_count": succeeded_revision_count,
        "status_counts": dict(statuses),
        "pending_agent_count": m.CurationArtifact.objects.filter(
            run_id__in=latest_run_ids, status="waiting_agent"
        ).count(),
        "changeset_count": m.ChangeSet.objects.filter(
            run_id__in=latest_run_ids
        ).count(),
        "missing_revision_count": len(revision_set - set(latest_by_revision)),
    }


def _wiki_coverage(revisions, graph):
    from catalog.services.knowledge_core import page_content
    from catalog.services.knowledge_workspace import block_dependency_state
    from catalog.services.knowledge_sources import locator_payload
    from rest_framework.exceptions import ValidationError

    by_claim = {node["id"]: set(node["document_revision_ids"]) for node in graph["nodes"]}
    scoped = set(map(str, revisions))
    covered, pages = set(), set()
    dependencies = m.KnowledgeBlockDependency.objects.filter(source_type="document_revision", source_id__in=revisions)
    for page in m.KnowledgePage.objects.filter(pk__in=dependencies.values("page_id")):
        blocks, _ = page_content(page)
        for block in blocks:
            if block.get("type") != "analysis" or not str(block.get("text") or "").strip() or not block.get("id"):
                continue
            refs = block.get("references") or []
            if not refs or not block_dependency_state(page, block["id"])["eligible"]:
                continue
            evidence = set()
            for ref in refs:
                if ref["type"] == "assertion":
                    statement_revisions = by_claim.get(str(ref["id"]))
                    if not statement_revisions:
                        break
                    evidence.update(statement_revisions)
                elif ref["type"] == "anchor":
                    anchor = m.EvidenceAnchor.objects.filter(pk=ref["id"], document_revision_id__in=revisions).first()
                    if not anchor:
                        break
                    try:
                        location = locator_payload(anchor)
                    except ValidationError:
                        break
                    evidence.add(location["document_revision_id"])
            else:
                if evidence:
                    covered.update(evidence)
                    pages.add(page.pk)
    return {"ready": bool(scoped) and covered == scoped, "page_count": len(pages),
            "covered_revision_count": len(covered), "missing_revision_ids": sorted(scoped - covered)}


def compare_source_manifest(editions, expected):
    """Compare the target site's active editions against the frozen input to the trial."""
    if not isinstance(expected, dict) or not expected:
        raise ValueError("验收清单里没有馆藏版本。")
    fields = ("catalog_revision", "document_revision", "text_checksum", "access")
    for edition, row in expected.items():
        if (not isinstance(row, list) or len(row) != len(fields)
                or not all(isinstance(value, str) and value for value in row)
                or not re.fullmatch(r"[a-f0-9]{64}", row[2])):
            raise ValueError("清单中每版应有书目修订、原文修订、文字指纹和阅读权限。")
        try:
            for key in (edition, row[0], row[1]):
                UUID(key)
        except (TypeError, ValueError) as exc:
            raise ValueError("清单中的版本编号无效。") from exc
    actual = {}
    for edition in editions:
        version = edition.active_catalog_revision
        actual[str(edition.pk)] = ([str(version.pk), str(version.document_revision_id),
            version.document_revision.text_checksum, version.reader_asset.access_status]
            if version and version.document_revision_id and version.reader_asset_id else [None] * len(fields))
    changed = {key: [field for field, current, previous in zip(fields, actual[key], expected[key])
                     if current != previous] for key in expected.keys() & actual.keys() if actual[key] != expected[key]}
    missing, extra = sorted(expected.keys() - actual.keys()), sorted(actual.keys() - expected.keys())
    return {"ready": not (missing or extra or changed), "expected": len(expected), "actual": len(actual),
            "matching": len(expected) - len(missing) - len(changed), "missing": missing,
            "additional": extra, "different": dict(sorted(changed.items()))}


def build_acceptance_snapshot(*, evaluation_set_id=None, generation_id=None, source_manifest=None) -> dict[str, Any]:
    editions = list(_published_editions())
    revision_ids = [
        edition.active_catalog_revision.document_revision_id
        for edition in editions
        if edition.active_catalog_revision and edition.active_catalog_revision.document_revision_id
    ]
    revision_set = set(revision_ids)
    structures = _structure_status(revision_ids)
    generation = None
    if generation_id:
        try:
            generation = m.SemanticIndexVersion.discovery_objects.filter(pk=UUID(str(generation_id))).first()
        except (ValueError, TypeError):
            generation = None
        generation = generation or m.SemanticIndexVersion.discovery_objects.filter(uid=str(generation_id)).first()
        if generation is None:
            raise ValueError("指定的 Discovery 索引代次不存在。")
    index = _index_gate(revision_ids, generation=generation)
    curation = _curation_gate(revision_ids)
    gold = claim_benchmark_gold_summary(evaluation_set_id=evaluation_set_id)
    graph = build_cross_document_candidate_graph(revision_ids=revision_set, statuses=("confirmed", "published"))
    wiki = _wiki_coverage(revision_set, graph)
    cross_work_required = len({edition.work_id for edition in editions}) > 1
    graph_counts = graph["counts"]
    from reading.external_library import published_work_relation_probe
    published_relation = published_work_relation_probe(revision_set) if cross_work_required else None

    assertion_count = m.Assertion.objects.filter(
        sources__document_revision_id__in=revision_set
    ).distinct().count()
    evidence_count = m.AssertionEvidence.objects.filter(
        assertion__sources__document_revision_id__in=revision_set
    ).distinct().count()
    page_count = m.KnowledgePage.objects.filter(
        Q(work_id__in=[edition.work_id for edition in editions])
        | Q(entity__assertion_participations__assertion__sources__document_revision_id__in=revision_set)
    ).distinct().count()
    human_review_count = m.ChangeItem.objects.filter(
        changeset__document_revision_id__in=revision_set,
        reviewed_by__isnull=False,
        reviewed_at__isnull=False,
    ).count()

    manifest_check = compare_source_manifest(editions, source_manifest) if source_manifest is not None else None
    blockers = []
    if manifest_check and not manifest_check["ready"]:
        blockers.append("source_manifest_mismatch")
    if len(editions) == 0:
        blockers.append("published_source_corpus_empty")
    if len(revision_set) != len(editions):
        blockers.append("active_document_revision_missing")
    if structures.get("ready", 0) != len(revision_set):
        blockers.append("document_spine_incomplete")
    if not index["ready"]:
        blockers.append(
            "candidate_discovery_generation_incomplete"
            if generation_id
            else "active_discovery_generation_incomplete"
        )
    if not curation["ready"]:
        blockers.append("whole_corpus_curation_incomplete")
    if assertion_count == 0 or evidence_count == 0:
        blockers.append("source_backed_assertions_missing")
    if not wiki["ready"]:
        blockers.append("source_backed_wiki_coverage_incomplete")
    if graph_counts["invalid_source_records"]:
        blockers.append("graph_source_integrity_failed")
    if cross_work_required and not published_relation["ready"]:
        blockers.append("source_backed_cross_work_edges_missing")
    if not gold["benchmark_ready"]:
        blockers.append("human_gold_incomplete")
    if human_review_count == 0:
        blockers.append("human_curation_review_missing")

    return {
        "schema": SCHEMA,
        "scope": "published_active_editions",
        "source": {
            "edition_count": len(editions),
            "revision_count": len(revision_set),
            "structure_status_counts": dict(structures),
            **({"manifest": manifest_check} if manifest_check else {}),
        },
        "index": index,
        "index_scope": "specified_candidate_generation" if generation_id else "active_generation",
        "curation": curation,
        "wiki": wiki,
        "cross_document_graph": {**graph_counts, "cross_work_required": cross_work_required,
                                 "assertion_statuses": graph["assertion_statuses"],
                                 "published_work_relation": published_relation},
        "knowledge": {
            "assertion_count": assertion_count,
            "evidence_count": evidence_count,
            "knowledge_page_count": page_count,
            "human_review_item_count": human_review_count,
        },
        "evaluation": gold,
        "completion": {
            "ready": not blockers,
            "blockers": blockers,
            "requires_human_review": True,
            "model_training_completed": False,
        },
    }

"""Build a source-backed cross-document candidate graph.

The graph is a review artifact. It never merges entities, creates a published
relation, or treats co-occurrence as an academic relation.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations, product
from django.db.models import Prefetch
from rest_framework.exceptions import ValidationError

from catalog import models as m
from catalog.services.knowledge_sources import digest, locator_payload


SCHEMA = "stl.social_science_cross_document_graph.v1"
MAX_NODES = 2000
MAX_EDGES = 5000


def _evidence(assertion, revision_ids):
    rows = []
    rejected = 0
    for evidence in assertion.graph_evidence:
        anchor = evidence.anchor
        if anchor.document_revision_id not in revision_ids:
            continue
        try:
            location = locator_payload(anchor)
        except ValidationError:
            rejected += 1
            continue
        segments = [{"page": s["page_number"], "start": s["start"], "end": s["end"],
                     "text_hash": s["content_hash"]} for s in location["segments"]]
        rows.append(
            {
                "anchor_id": str(anchor.pk),
                "document_revision_id": str(anchor.document_revision_id),
                "anchor_hash": anchor.content_hash,
                "stance": evidence.stance,
                "segments": segments,
            }
        )
    return rows, rejected


def _node(assertion, sources, evidence):
    participants = []
    for participant in assertion.participants.all():
        if participant.entity_id:
            participants.append(
                {
                    "role": participant.role,
                    "entity_id": str(participant.entity_id),
                    "label": participant.entity.label,
                    "kind": participant.entity.kind,
                }
            )
        elif participant.work_id:
            participants.append({"role": participant.role, "work_id": str(participant.work_id)})
        elif participant.edition_id:
            participants.append({"role": participant.role, "edition_id": str(participant.edition_id)})
    revision_ids = sorted({str(source.document_revision_id) for source in sources if source.document_revision_id})
    return {
        "id": str(assertion.pk),
        "text": assertion.text,
        "category": assertion.category,
        "predicate": assertion.predicate,
        "direction": assertion.direction,
        "expression": assertion.expression,
        "conditions": assertion.conditions,
        "origin": assertion.origin,
        "document_revision_ids": revision_ids,
        "participants": participants,
        "sources": [
            {
                "document_revision_id": str(source.document_revision_id),
                "edition_id": str(source.document_revision.asset.edition_id),
                "work_id": str(source.document_revision.asset.edition.work_id),
                "node_id": str(source.node_id) if source.node_id else None,
                "attribution_id": str(source.attribution_id) if source.attribution_id else None,
                "expression": source.expression,
                "provenance": source.provenance,
            }
            for source in sources
        ],
        "evidence": evidence,
    }


def _signature(node):
    participants = tuple(
        sorted(
            (row["role"], row.get("entity_id", ""), row.get("work_id", ""), row.get("edition_id", ""))
            for row in node["participants"]
        )
    )
    voices = sorted({(row["expression"], row["attribution_id"] or "") for row in node["sources"]})
    return digest([node["text"].strip(), node["predicate"], node["direction"], node["expression"],
                   voices, participants, node.get("conditions") or {}])


def _cross_revision_pairs(ids, nodes):
    groups = defaultdict(list)
    for identifier in dict.fromkeys(ids):
        groups[frozenset(nodes[identifier]["document_revision_ids"])].append(identifier)
    for (left_revisions, left), (right_revisions, right) in combinations(groups.items(), 2):
        if left_revisions.isdisjoint(right_revisions):
            yield from product(left, right)


def build_cross_document_candidate_graph(*, revision_ids=None, limit=0, statuses=None):
    """Return bounded candidate edges with every edge tied to source evidence.

    Draft and confirmed assertions are included so the graph supports review
    before publication. It remains read-only and every edge carries its source
    revisions and review requirement.
    """

    sources = m.AssertionSource.objects.filter(document_revision__isnull=False).select_related("document_revision__asset__edition", "node")
    evidence = m.AssertionEvidence.objects.select_related("anchor__document_revision__asset__edition")
    if revision_ids is not None:
        selected = tuple(revision_ids)
        sources = sources.filter(document_revision_id__in=selected)
        evidence = evidence.filter(anchor__document_revision_id__in=selected)
    evidence = evidence.order_by("anchor_id", "pk").prefetch_related(Prefetch(
        "anchor__segments", queryset=m.EvidenceSegment.objects.select_related("page", "node"), to_attr="locator_segments"))
    allowed_statuses = tuple(statuses or ("draft", "confirmed", "published"))
    assertions = (
        m.Assertion.objects.filter(status__in=allowed_statuses, pk__in=sources.values("assertion_id"))
        .prefetch_related("participants__entity",
            Prefetch("sources", queryset=sources.order_by("document_revision_id", "pk"), to_attr="graph_sources"),
            Prefetch("evidence", queryset=evidence, to_attr="graph_evidence"))
        .order_by("pk")
    )
    if limit:
        assertions = assertions[: min(limit, MAX_NODES)]
    nodes = {}
    by_entity = defaultdict(list)
    by_signature = defaultdict(list)
    rejected = 0
    for assertion in assertions.iterator(chunk_size=64):
        owned = [s for s in assertion.graph_sources
                 if s.edition_id in (None, s.document_revision.asset.edition_id)
                 and s.work_id in (None, s.document_revision.asset.edition.work_id)
                 and (not s.node_id or s.node.document_revision_id == s.document_revision_id)]
        rejected += len(assertion.graph_sources) - len(owned)
        links, invalid = _evidence(assertion, {s.document_revision_id for s in owned})
        rejected += invalid
        if not links:
            continue
        supported = {link["document_revision_id"] for link in links}
        node = _node(assertion, [s for s in owned if str(s.document_revision_id) in supported], links)
        nodes[node["id"]] = node
        by_signature[_signature(node)].append(node["id"])
        for participant in node["participants"]:
            if participant.get("entity_id"):
                by_entity[participant["entity_id"]].append(node["id"])

    edges = []
    seen = set()

    def add_edge(left, right, kind, basis):
        if left == right:
            return
        pair = tuple(sorted((left, right)))
        key = (pair, kind)
        if key in seen or len(edges) >= MAX_EDGES:
            return
        left_revisions = set(nodes[left]["document_revision_ids"])
        right_revisions = set(nodes[right]["document_revision_ids"])
        left_works = {s["work_id"] for s in nodes[left]["sources"]}
        right_works = {s["work_id"] for s in nodes[right]["sources"]}
        seen.add(key)
        edges.append(
            {
                "source_assertion_id": left,
                "target_assertion_id": right,
                "candidate_relation": kind,
                "basis": basis,
                "requires_human_review": True,
                "source_revision_ids": sorted(left_revisions | right_revisions),
                "source_work_ids": sorted(left_works | right_works),
                "cross_work": left_works.isdisjoint(right_works),
            }
        )

    for signature, ids in by_signature.items():
        if len(edges) >= MAX_EDGES:
            break
        for left, right in _cross_revision_pairs(ids, nodes):
            left_stance = sorted(row["stance"] for row in nodes[left]["evidence"])
            right_stance = sorted(row["stance"] for row in nodes[right]["evidence"])
            kind = "possible_conflict_candidate" if "opposes" in left_stance + right_stance else "same_claim_signature"
            add_edge(left, right, kind, {"signature": signature, "left_stance": left_stance, "right_stance": right_stance})
            if len(edges) >= MAX_EDGES:
                break
    for entity_id, ids in by_entity.items():
        if len(edges) >= MAX_EDGES:
            break
        for left, right in _cross_revision_pairs(ids, nodes):
            add_edge(left, right, "shared_entity_context", {"entity_id": entity_id})
            if len(edges) >= MAX_EDGES:
                break

    return {
        "schema": SCHEMA,
        "scope": "candidate_assertions_with_current_source_evidence",
        "assertion_statuses": list(allowed_statuses),
        "algorithm": "bounded_source_backed_candidate_edges_v2",
        "automatic_identity_merge": False,
        "automatic_relation_publication": False,
        "nodes": list(nodes.values()),
        "edges": edges,
        "counts": {"nodes": len(nodes), "edges": len(edges), "invalid_source_records": rejected,
                   "cross_work_edges": sum(edge["cross_work"] for edge in edges)},
    }

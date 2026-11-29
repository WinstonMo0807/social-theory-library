"""Query-local evidence graph, projected from published source-specific assertions.

Personalized PageRank ranks a small bipartite retrieval graph. It does not infer
academic relations, merge identities, or count agreement as scholarly truth.
No graph database, generated community report, or model call is involved.
"""
from collections import defaultdict
from uuid import UUID

from django.db.models import Exists, OuterRef, Prefetch, Q

from catalog import models as m
from catalog.discovery_index_models import DiscoveryDocument
from catalog.services.knowledge_public import assertion_public, public_entities, prime_assertion_visibility
from catalog.services.publication_eligibility import active_document_revision_q, current_retrieval_source_q

VERSION = "source_assertion_ppr_scope_v2"
ENTITY_SEEDS = 8
RAW_SEEDS = 8
ASSERTIONS = 32
ROUNDS = 2
ANCHORS = 64
PASSAGES = 20
NODES = 256
CONNECTIONS = 1024
# General mentions/cooccurrence never open another expansion hop. These codes
# retain their original direction, expression and evidence stance in the path.
BRIDGE_PREDICATES = {"uses", "criticizes", "inherits", "develops", "cites", "responds_to",
    "proposes", "defines", "interprets", "explains", "influences", "influence", "criticism"}


def _statements(queryset):
    # Oversized editorial records remain readable through the knowledge API;
    # they do not monopolize an interactive query's expansion budget.
    return queryset.annotate(
        has_evidence=Exists(m.AssertionEvidence.objects.filter(assertion_id=OuterRef("pk"))),
        too_many_sources=Exists(m.AssertionSource.objects.filter(assertion_id=OuterRef("pk"))[32:33]),
        too_many_participants=Exists(m.AssertionParticipant.objects.filter(assertion_id=OuterRef("pk"))[64:65]),
        too_many_evidence=Exists(m.AssertionEvidence.objects.filter(assertion_id=OuterRef("pk"))[64:65]),
    ).filter(too_many_sources=False, too_many_participants=False, too_many_evidence=False).prefetch_related(
        Prefetch("sources", queryset=m.AssertionSource.objects.all(), to_attr="retrieval_sources"),
        Prefetch("participants", queryset=m.AssertionParticipant.objects.all(), to_attr="retrieval_participants"))


def _visible_statements(queryset, visibility):
    statements = list(_statements(queryset))
    prime_assertion_visibility(statements, visibility)
    return [s for s in statements if assertion_public(s, visibility=visibility)]


def _source_overlap(rows):
    result = Q(pk__in=[])
    for row in rows[:RAW_SEEDS]:
        if row.get("document_revision_id") and row.get("pdf_page") and row.get("end_offset", 0) > row.get("start_offset", 0):
            result |= Q(anchor__document_revision_id=row["document_revision_id"],
                anchor__segments__page__page_number=row["pdf_page"],
                anchor__segments__start__lt=row["end_offset"], anchor__segments__end__gt=row["start_offset"])
    return result


def _current_segments(anchor_ids, access_statuses):
    return m.EvidenceSegment.objects.filter(anchor_id__in=anchor_ids).filter(
        active_document_revision_q(revision_prefix="anchor__document_revision"),
        current_retrieval_source_q(asset_prefix="anchor__document_revision__asset", access_statuses=access_statuses),
    ).select_related("anchor").prefetch_related("page").order_by("anchor_id", "order")


def _valid_segment(segment):
    from catalog.services.knowledge_sources import digest
    return (segment.page.document_revision_id == segment.anchor.document_revision_id
        and digest(segment.page.text) == segment.page.content_hash
        and 0 <= segment.start < segment.end <= len(segment.page.text)
        and digest(segment.page.text[segment.start:segment.end]) == segment.content_hash)


def _ppr(adjacency, seeds, *, damping=0.85, diagnostics=None):
    """Deterministic personalized random walk; dangling mass returns to seeds."""
    total = sum(seeds.values())
    if not total:
        return {}, 0
    restart = {key: value / total for key, value in seeds.items()}
    scores = {key: restart.get(key, 0.0) for key in adjacency}
    for iteration in range(40):
        dangling = sum(value for key, value in scores.items() if not adjacency[key])
        next_scores = {key: (1 - damping + damping * dangling) * restart.get(key, 0.0) for key in adjacency}
        for key, neighbors in adjacency.items():
            if neighbors:
                groups = defaultdict(list)
                for neighbor in neighbors:
                    # Entity, assertion and original evidence types receive equal
                    # outgoing mass; a popular type cannot absorb all transitions.
                    groups[neighbor.split(":", 1)[0]].append(neighbor)
                for group in groups.values():
                    share = damping * scores[key] / len(groups) / len(group)
                    for neighbor in group:
                        next_scores[neighbor] += share
        delta = sum(abs(next_scores[key] - scores[key]) for key in scores)
        scores = next_scores
        if delta < 1e-8:
            break
    if diagnostics is not None:
        diagnostics.update(damping=damping, restart=1-damping, residual=delta,
                           mass=sum(scores.values()), converged=delta < 1e-8)
    return scores, iteration + 1


def _scope_documents(generation, scopes, filters, access_statuses):
    rows = DiscoveryDocument.objects.filter(generation=generation, channel="passages", keyword_ready=True,
        access_status__in=access_statuses).filter(
            active_document_revision_q(revision_prefix="document_revision"),
            current_retrieval_source_q(asset_prefix="document_revision__asset", access_statuses=access_statuses))
    if scopes is not None:
        rows = rows.filter(scope_token__in=scopes)
    if filters.get("languages"):
        from catalog.services.semantic_search import _language_filter_values
        rows = rows.filter(payload__language__in=_language_filter_values(filters["languages"]))
    return rows


def _statement_parts(statement, docs, access_statuses):
    """All required sources must be in the induced graph, before its degrees exist."""
    links = list(statement.evidence.order_by("anchor_id").values("anchor_id", "stance")[:ANCHORS + 1])
    if not links or len(links) > ANCHORS:
        return None
    ids = {v["anchor_id"] for v in links}
    parts = list(_current_segments(ids, access_statuses)[:257])
    if not parts or len(parts) > 256 or any(not _valid_segment(v) for v in parts):
        return None
    # An inactive segment may have disappeared from the access-filtered queryset.
    if len(parts) != m.EvidenceSegment.objects.filter(anchor_id__in=ids).count():
        return None
    if any(not source.document_revision_id for source in statement.retrieval_sources):
        return None
    revisions = {v.anchor.document_revision_id for v in parts}
    revisions.update(s.document_revision_id for s in statement.retrieval_sources if s.document_revision_id)
    visible = set(docs.filter(document_revision_id__in=revisions).values_list("document_revision_id", flat=True).distinct())
    if visible != revisions:
        return None
    return links, parts


def _graph_recall(query, raw_rows, access_statuses, *, generation, scopes, filters):
    """Return original-text document references, plus measured graph coverage."""
    from catalog.services.knowledge_entity_queries import mentioned_entities
    metadata = {"algorithm": VERSION, "status": "no_evidence", "entity_seeds": 0, "raw_seeds": 0,
        "assertions": 0, "anchors": 0, "candidates": 0, "rounds": 0, "iterations": 0,
        "truncated": False, "limits": {"assertions": ASSERTIONS, "anchors": ANCHORS, "passages": PASSAGES, "rounds": ROUNDS}}
    if not generation or scopes == []:
        return [], metadata
    docs = _scope_documents(generation, scopes, filters, access_statuses)
    entities = mentioned_entities(query, public_entities().filter(
        assertion_participations__assertion__status="published",
        assertion_participations__assertion__sources__document_revision_id__in=docs.values("document_revision_id")).distinct(), limit=ENTITY_SEEDS + 1)
    metadata["truncated"] = len(entities) > ENTITY_SEEDS
    seeds = {f"e:{entity.pk}": 1.0 for entity in entities[:ENTITY_SEEDS]}
    frontier = {entity.pk for entity in entities[:ENTITY_SEEDS]}
    metadata["entity_seeds"] = len(frontier)
    raw_ids = list(m.AssertionEvidence.objects.filter(_source_overlap(raw_rows),
        anchor__document_revision_id__in=docs.values("document_revision_id"),
        assertion__status="published").order_by("assertion_id").values_list("assertion_id", flat=True).distinct()[:ASSERTIONS + 1])
    metadata["truncated"] |= len(raw_ids) > ASSERTIONS
    raw_ids = set(raw_ids[:ASSERTIONS])
    visible, seen, visibility = {}, set(), {}
    adjacency = defaultdict(set)
    valid_links, valid_parts = [], {}
    def connect(left, right):
        if len(set(adjacency) | {left, right}) > NODES:
            metadata["truncated"] = True
            return False
        if right not in adjacency.get(left, ()) and sum(map(len, adjacency.values())) + 2 > CONNECTIONS:
            metadata["truncated"] = True
            return False
        adjacency[left].add(right)
        adjacency[right].add(left)
        return True
    for round_number in range(ROUNDS):
        condition = Q(participants__entity_id__in=frontier)
        if round_number == 0:
            condition |= Q(pk__in=raw_ids)
        remaining = ASSERTIONS - len(seen)
        if remaining <= 0 or (not frontier and not (round_number == 0 and raw_ids)):
            break
        candidates = list(m.Assertion.objects.filter(condition, status="published",
            sources__document_revision_id__in=docs.values("document_revision_id")).exclude(pk__in=seen)
            .order_by("pk").values_list("pk", flat=True).distinct()[:remaining + 1])
        metadata["truncated"] |= len(candidates) > remaining
        selected = candidates[:remaining]
        seen.update(selected)
        next_frontier = set()
        for statement in _visible_statements(m.Assertion.objects.filter(pk__in=selected), visibility):
            # A bibliographic reference or historical manual confirmation alone
            # cannot supply a graph edge to original-text retrieval.
            if not statement.has_evidence:
                continue
            checked = _statement_parts(statement, docs, access_statuses)
            if checked is None:
                continue
            links, parts = checked
            if len({v["anchor_id"] for v in valid_links} | {v["anchor_id"] for v in links}) > ANCHORS or len(set(valid_parts) | {v.pk for v in parts}) > 256:
                metadata["truncated"] = True
                continue
            proposed_nodes = {f"a:{statement.pk}", *[f"e:{p.entity_id}" for p in statement.retrieval_participants if p.entity_id],
                              *[f"p:{link['anchor_id']}" for link in links]}
            if len(set(adjacency) | proposed_nodes) > NODES or sum(map(len, adjacency.values())) + 2 * (len(proposed_nodes)-1) > CONNECTIONS:
                metadata["truncated"] = True
                continue
            visible[statement.pk] = statement
            valid_links.extend({**link, "assertion_id": statement.pk} for link in links)
            for part in parts:
                valid_parts[part.pk] = part
            key = f"a:{statement.pk}"
            adjacency[key]
            if statement.pk in raw_ids:
                for link in links:
                    seeds[f"p:{link['anchor_id']}"] = 1.0
            for participant in statement.retrieval_participants:
                if not participant.entity_id:
                    continue
                entity_key = f"e:{participant.entity_id}"
                connect(key, entity_key)
                if statement.predicate in BRIDGE_PREDICATES and len(next_frontier) < 64:
                    next_frontier.add(participant.entity_id)
            for link in links:
                connect(key, f"p:{link['anchor_id']}")
        frontier = next_frontier - frontier
        metadata["rounds"] = round_number + 1
    seeds = {key: value for key, value in seeds.items() if key in adjacency}
    metadata.update(assertions=len(visible), entity_seeds=sum(k.startswith("e:") for k in seeds), raw_seeds=sum(k.startswith("p:") for k in seeds),
                    nodes=len(adjacency), connections=sum(map(len, adjacency.values())))
    if not seeds:
        return [], metadata
    links = valid_links
    # Evidence roles affect the explanation, not agreement-weighted voting.
    for link in links:
        a, evidence = f"a:{link['assertion_id']}", f"p:{link['anchor_id']}"
        adjacency[a].add(evidence)
        adjacency[evidence].add(a)
    seed_types = {key.split(":", 1)[0] for key in seeds}
    for kind in seed_types:
        keys = [key for key in seeds if key.startswith(kind + ":")]
        for key in keys:
            seeds[key] = 1 / len(seed_types) / len(keys)
    scores, iterations = _ppr(adjacency, seeds, diagnostics=metadata)
    anchors = sorted({link["anchor_id"] for link in links}, key=lambda key: (-scores.get(f"p:{key}", 0), str(key)))
    metadata.update(anchors=len(anchors), iterations=iterations)
    segments = defaultdict(list)
    source_segments = list(valid_parts.values())
    metadata["truncated"] |= len(source_segments) > 256
    for segment in source_segments:
        if _valid_segment(segment):
            segments[segment.anchor_id].append(segment)
    # Each book/version/range is retained independently. Query the active index
    # projection under exactly the same source scopes as lexical/vector recall.
    scope = Q(pk__in=[])
    for parts in segments.values():
        for part in parts:
            scope |= Q(document_revision_id=part.anchor.document_revision_id, payload__pdf_page=part.page.page_number)
    docs = docs.filter(scope)
    if scopes is not None:
        docs = docs.filter(scope_token__in=scopes)
    if filters.get("languages"):
        from catalog.services.semantic_search import _language_filter_values
        docs = docs.filter(payload__language__in=_language_filter_values(filters["languages"]))
    # OCR pages can have many projected lines. Explicitly report this cap; never
    # materialize a whole collection or a dense all-entity similarity matrix.
    documents = list(docs.only("id", "document_revision_id", "source_revision", "payload", "start_offset", "end_offset").order_by("pk")[:1201])
    metadata["truncated"] |= len(documents) > 1200
    by_anchor = defaultdict(list)
    for link in links:
        by_anchor[link["anchor_id"]].append(str(link["assertion_id"]))
    candidates, ranks = {}, {}
    from catalog.services.knowledge_workspace import source_hash
    assertion_hashes = {str(key): source_hash("assertion", key) for key in visible}
    for anchor_id in anchors:
        for doc in documents[:1200]:
            start = int(doc.payload.get("source_start_offset") or 0) + doc.start_offset
            end = int(doc.payload.get("source_start_offset") or 0) + doc.end_offset
            if not any(part.anchor.document_revision_id == doc.document_revision_id
                and part.page.page_number == doc.payload.get("pdf_page") and part.start < end and part.end > start
                for part in segments[anchor_id]):
                continue
            key = str(doc.pk)
            value = candidates.setdefault(key, {"id": key, "source_revision": doc.source_revision, "knowledge_assertion_ids": [],
                "derived_kind": "graph", "generation": str(generation.pk), "paths": [],
                "document_revision_id": str(doc.document_revision_id)})
            value["knowledge_assertion_ids"] = list(dict.fromkeys([*value["knowledge_assertion_ids"], *by_anchor[anchor_id]]))[:4]
            value["paths"].append({"kind": "graph", "anchor_id": str(anchor_id), "assertion_ids": by_anchor[anchor_id],
                "assertion_hashes": {key: assertion_hashes[key] for key in by_anchor[anchor_id]},
                "evidence_segments": [{"page": p.page.page_number, "start": p.start, "end": p.end, "text_hash": p.content_hash}
                    for p in segments[anchor_id]]})
            ranks[key] = max(ranks.get(key, 0), scores.get(f"p:{anchor_id}", 0))
    metadata["truncated"] |= len(candidates) > PASSAGES
    result = [candidates[key] for key in sorted(candidates, key=lambda key: (-ranks[key], key))[:PASSAGES]]
    metadata.update(candidates=len(result), status="ready" if result else "no_current_originals")
    return result, metadata


def _wiki_block_parts(page, block, docs, access_statuses):
    """One shared gate for recall and final/history checks; no new candidates."""
    from catalog.services.editorial_blocks import block_references, resolve_target
    from catalog.services.knowledge_workspace import block_dependency_state, ENTITY_PROFILES
    from django.http import Http404
    from rest_framework.exceptions import PermissionDenied, ValidationError
    if page.status != "published" or not block_dependency_state(page, block["id"])["eligible"]:
        return None
    dependencies = list(page.dependencies.filter(block_id=block["id"])[:129])
    if len(dependencies) > 128:
        return None
    for dependency in dependencies:
        kind, key = dependency.source_type, dependency.source_id
        if kind == "document_revision":
            allowed = docs.filter(document_revision_id=key).exists()
        elif kind == "work":
            allowed = docs.filter(document_revision__asset__edition__work_id=key).exists()
        elif kind == "knowledge_page":
            allowed = False  # nested synthesis needs a transitive proof
        elif kind == "assertion":
            statements = _visible_statements(m.Assertion.objects.filter(pk=key, status="published"), {})
            allowed = bool(statements and _statement_parts(statements[0], docs, access_statuses))
        elif kind == "anchor":
            allowed = m.EvidenceAnchor.objects.filter(pk=key,
                document_revision_id__in=docs.values("document_revision_id")).exists()
        elif kind == "entity":
            allowed = public_entities().filter(pk=key).exists()
        else:
            allowed = kind in ENTITY_PROFILES  # public reference checked below
        if not allowed:
            return None
    anchors, assertion_ids = set(), []
    references = block_references(block)
    if len(references) > 32:
        return None
    for ref in references:
        try:
            resolve_target(ref, public=True)
        except (Http404, PermissionDenied, ValidationError):
            return None
        if ref["type"] == "anchor":
            anchors.add(ref["id"])
        elif ref["type"] == "assertion":
            statement = _visible_statements(m.Assertion.objects.filter(pk=ref["id"], status="published"), {})
            if not statement or _statement_parts(statement[0], docs, access_statuses) is None:
                return None
            anchors.update(statement[0].evidence.values_list("anchor_id", flat=True))
            assertion_ids.append(str(ref["id"]))
        elif ref["type"] in {"knowledge_page", "span"}:
            return None
    if not anchors or len(anchors) > ANCHORS:
        return None
    parts = list(_current_segments(anchors, access_statuses)[:257])
    if (not parts or len(parts) > 256 or any(not _valid_segment(p) for p in parts)
            or len(parts) != m.EvidenceSegment.objects.filter(anchor_id__in=anchors).count()):
        return None
    revisions = {p.anchor.document_revision_id for p in parts}
    if set(docs.filter(document_revision_id__in=revisions).values_list("document_revision_id", flat=True).distinct()) != revisions:
        return None
    return parts, assertion_ids


def _wiki_recall(query, access_statuses, *, generation, scopes, filters, limit):
    """Published blocks are pointers; only current original passages leave here."""
    from catalog.services.knowledge_sources import digest
    docs = _scope_documents(generation, scopes, filters, access_statuses)
    pages = m.KnowledgePage.objects.filter(status="published").filter(
        Q(title__icontains=query) | Q(body_blocks__icontains=query)).order_by("id")[:31]
    results, seen = [], set()
    metadata = {"status": "no_evidence", "pages_scanned": 0, "truncated": False, "ineligible_blocks": 0}
    page_rows = list(pages)
    metadata["truncated"] = len(page_rows) > 30
    scanned_blocks = 0
    for page in page_rows[:30]:
        metadata["pages_scanned"] += 1
        for block in page.body_blocks:
            scanned_blocks += 1
            if scanned_blocks > 120:
                metadata.update(truncated=True, status="ready" if results else "no_evidence")
                return results, metadata
            if query.casefold() not in (page.title + " " + str(block.get("text", ""))).casefold():
                continue
            checked = _wiki_block_parts(page, block, docs, access_statuses)
            if checked is None:
                metadata["ineligible_blocks"] += 1
                continue
            parts, assertion_ids = checked
            query_parts = Q(pk__in=[])
            for part in parts:
                query_parts |= Q(document_revision_id=part.anchor.document_revision_id, payload__pdf_page=part.page.page_number)
            for doc in docs.filter(query_parts).order_by("id")[:1200]:
                start = int(doc.payload.get("source_start_offset") or 0) + doc.start_offset
                end = int(doc.payload.get("source_start_offset") or 0) + doc.end_offset
                matched = [p for p in parts if p.anchor.document_revision_id == doc.document_revision_id
                    and p.page.page_number == doc.payload.get("pdf_page") and p.start < end and p.end > start]
                if not matched or str(doc.pk) in seen:
                    continue
                seen.add(str(doc.pk))
                results.append({"id": str(doc.pk), "source_revision": doc.source_revision,
                    "document_revision_id": str(doc.document_revision_id), "generation": str(generation.pk),
                    "derived_kind": "wiki", "knowledge_assertion_ids": assertion_ids[:4],
                    "paths": [{"kind": "wiki", "page_id": str(page.pk), "block_id": str(block["id"]),
                        "block_hash": digest(block),
                        "anchor_ids": sorted({str(p.anchor_id) for p in matched}),
                        "evidence_segments": [{"page": p.page.page_number, "start": p.start, "end": p.end, "text_hash": p.content_hash} for p in matched]}]})
                if len(results) >= limit:
                    metadata.update(status="ready", truncated=True)
                    return results, metadata
    metadata["status"] = "ready" if results else "no_evidence"
    return results, metadata


def recall(query, raw_rows, access_statuses, *, generation, scopes, filters, limit=20, request_context=None):
    """Shared graph/Wiki budget. B owns final revalidation, dedupe and reranking."""
    limit = min(PASSAGES, max(0, int(limit)))
    if not limit or not generation or scopes == []:
        return [], {"algorithm": VERSION, "status": "no_evidence", "candidates": 0}
    graph, metadata = _graph_recall(query, raw_rows, access_statuses, generation=generation, scopes=scopes, filters=filters)
    wiki, wiki_metadata = _wiki_recall(query, access_statuses, generation=generation, scopes=scopes, filters=filters, limit=limit)
    selected, seen = [], {}
    for index in range(max(len(graph), len(wiki))):
        for rows in (graph, wiki):
            if index >= len(rows):
                continue
            row = rows[index]
            if row["id"] in seen:
                previous = seen[row["id"]]
                previous["paths"].extend(row["paths"])
                previous["knowledge_assertion_ids"] = list(dict.fromkeys(previous["knowledge_assertion_ids"] + row["knowledge_assertion_ids"]))[:4]
            elif len(selected) < limit:
                selected.append(row)
                seen[row["id"]] = row
    metadata.update(wiki=wiki_metadata, candidates=len(selected), limit=limit,
                    status="ready" if selected else "no_evidence", score_semantics="candidate_order_only")
    for rank, row in enumerate(selected, 1):
        row["paths"] = row["paths"][:8]
        row["anchor_id"] = next((path.get("anchor_id") or (path.get("anchor_ids") or [None])[0] for path in row["paths"]), None)
        row["retrieved_via"] = [{"kind": path["kind"], "rank": rank,
            "source_id": path.get("page_id") or path.get("anchor_id"),
            "source_revision": row["source_revision"], "assertion_ids": path.get("assertion_ids", row["knowledge_assertion_ids"])}
            for path in row["paths"]]
        row["locator"] = {"document_revision_id": row["document_revision_id"], "anchor_id": row["anchor_id"]}
    return selected, metadata


def revalidate_paths(rows, references, access_statuses, *, generation, scopes, filters):
    """Filter already selected paths in place; never recall, expand or run PPR.

    Base lexical/vector hits survive loss of an auxiliary explanation. A hit
    admitted only by a now-invalid derived block is removed. No new row or
    path is created, and original ordering/scores are retained.
    """
    from catalog.services.knowledge_sources import digest
    from catalog.services.knowledge_workspace import source_hash
    docs = (_scope_documents(generation, scopes, filters, access_statuses)
            if generation and scopes != [] else DiscoveryDocument.objects.none())
    current = {str(doc.pk): doc for doc in docs.filter(pk__in=[row["id"] for row in rows])
               .only("id", "source_revision", "document_revision_id")}
    statement_cache, block_cache, page_cache = {}, {}, {}
    def statement_parts(key):
        if key not in statement_cache:
            if len(statement_cache) >= ASSERTIONS:
                return None
            try:
                identity = UUID(key)
            except (TypeError, ValueError):
                return None
            values = _visible_statements(m.Assertion.objects.filter(pk=identity, status="published"), {})
            statement_cache[key] = _statement_parts(values[0], docs, access_statuses) if values else None
        return statement_cache[key]
    def overlaps(part, row):
        return (str(part.anchor.document_revision_id) == str(row.get("document_revision_id"))
            and part.page.page_number == row.get("pdf_page") and part.start < row.get("end_offset", 0)
            and part.end > row.get("start_offset", 0))
    def same_segments(path, parts):
        original = {(row.get("page"), row.get("start"), row.get("end"), row.get("text_hash"))
                    for row in path.get("evidence_segments", [])}
        actual = {(p.page.page_number, p.start, p.end, p.content_hash) for p in parts}
        return bool(original) and original == actual
    output = []
    for row in rows:
        reference = references.get(row["id"], {})
        paths = reference.get("paths", [])
        if not paths:
            output.append(row)
            continue
        doc = current.get(str(row["id"]))
        valid_paths, assertions = [], []
        if doc and doc.source_revision == row.get("source_revision") and str(doc.document_revision_id) == str(row.get("document_revision_id")):
            for path in paths[:8]:
                if path.get("kind") == "graph":
                    ids = path.get("assertion_ids", [])
                    if not ids or len(ids) > ASSERTIONS or set(ids) != set(path.get("assertion_hashes", {})):
                        continue
                    parts_by_id, valid = {}, True
                    for key in ids:
                        checked = statement_parts(key)
                        if checked is None or source_hash("assertion", key) != path["assertion_hashes"][key]:
                            valid = False
                            break
                        links, parts = checked
                        if str(path.get("anchor_id")) not in {str(link["anchor_id"]) for link in links}:
                            valid = False
                            break
                        parts_by_id.update({p.pk: p for p in parts if str(p.anchor_id) == path["anchor_id"]})
                    parts = list(parts_by_id.values())
                    if valid and same_segments(path, parts) and any(overlaps(p, row) for p in parts):
                        valid_paths.append(path)
                        assertions.extend(ids)
                elif path.get("kind") == "wiki":
                    key = (path.get("page_id"), path.get("block_id"), path.get("block_hash"))
                    if key not in block_cache:
                        if len(block_cache) >= PASSAGES:
                            continue
                        try:
                            page_id = str(UUID(str(key[0])))
                        except (TypeError, ValueError):
                            continue
                        if page_id not in page_cache:
                            page_cache[page_id] = m.KnowledgePage.objects.filter(pk=page_id, status="published").first()
                        page = page_cache[page_id]
                        block = next((b for b in page.body_blocks if str(b["id"]) == str(key[1])), None) if page else None
                        block_cache[key] = (_wiki_block_parts(page, block, docs, access_statuses)
                            if block and digest(block) == key[2] else None)
                    checked = block_cache.get(key)
                    if checked is None:
                        continue
                    parts, ids = checked
                    matched = [part for part in parts if overlaps(part, row)]
                    if (same_segments(path, matched)
                            and {str(p.anchor_id) for p in matched} == set(path.get("anchor_ids", []))):
                        valid_paths.append(path)
                        assertions.extend(ids)
        row["paths"] = valid_paths
        row["knowledge_assertion_ids"] = list(dict.fromkeys(assertions))[:4]
        row.pop("knowledge_paths", None)
        sources = {(path["kind"], path.get("page_id") or path.get("anchor_id")) for path in valid_paths}
        row["retrieved_via"] = [value for value in reference.get("retrieved_via", [])
                                if (value.get("kind"), value.get("source_id")) in sources]
        if valid_paths or row.get("family_ranks"):
            output.append(row)
    return output


def enrich_paths(rows, references):
    """Revalidate explanations on every response, including stored sessions."""
    from catalog.services.academic_vocabulary import PREDICATES
    ids = set()
    requested = {}
    for row in rows:
        values = []
        for value in references.get(row["id"], {}).get("knowledge_assertion_ids", [])[:4]:
            try:
                values.append(UUID(str(value)))
            except (ValueError, TypeError):
                continue
        requested[row["id"]] = values
        ids.update(values)
    if not ids:
        return rows
    visibility = {}
    statements = {s.pk: s for s in _visible_statements(
        m.Assertion.objects.filter(pk__in=sorted(ids, key=str)[:ASSERTIONS], status="published"), visibility)}
    segments = defaultdict(list)
    links = list(m.AssertionEvidence.objects.filter(assertion_id__in=statements)
        .order_by("assertion_id", "anchor_id")[:ANCHORS])
    by_anchor = defaultdict(list)
    for link in links:
        by_anchor[link.anchor_id].append(link)
    for part in m.EvidenceSegment.objects.filter(anchor_id__in=by_anchor).select_related("anchor").prefetch_related("page").order_by("anchor_id", "order")[:256]:
        if _valid_segment(part):
            for link in by_anchor[part.anchor_id]:
                segments[link.assertion_id].append((part, link.stance))
    for row in rows:
        paths = []
        for identity in requested[row["id"]]:
            statement = statements.get(identity)
            if not statement:
                continue
            overlaps = [(part, stance) for part, stance in segments[identity]
                if str(part.anchor.document_revision_id) == row.get("document_revision_id")
                and part.page.page_number == row.get("pdf_page")
                and part.start < row.get("end_offset", 0) and part.end > row.get("start_offset", 0)]
            if overlaps:
                paths.append({"assertion_id": str(identity), "predicate": statement.predicate,
                    "predicate_label":PREDICATES.get(statement.predicate, statement.predicate),
                    "direction": statement.direction, "expression": statement.expression,
                    "evidence": [{"anchor_id": str(part.anchor_id), "stance": stance} for part, stance in overlaps],
                    "participants": [{"entity_id": str(p.entity_id) if p.entity_id else None,
                        "work_id": str(p.work_id) if p.work_id else None, "role": p.role} for p in statement.retrieval_participants],
                    "meaning": "retrieval_relatedness"})
        row["knowledge_paths"] = paths
        row["knowledge_assertion_ids"] = [path["assertion_id"] for path in paths]
    return rows

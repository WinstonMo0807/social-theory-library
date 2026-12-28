"""Pinned, local WeKnora Standard candidate provider. The catalog owns every citation."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID

import httpx
from rest_framework.exceptions import ValidationError

from catalog.discovery_index_models import DiscoveryDocument, DiscoverySourceState
from catalog.services.discovery_inference import embed_texts, DiscoveryInferenceError
from catalog.services.discovery_projection import active_generation, validate_discovery_results
from .locators import attach_locators, current_source_locators

MAX_SCOPE = 120
MAX_PILOT = 2400
BATCH = 100
ORIGIN = "http://127.0.0.1:59445/api/v1/"


class Unavailable(Exception):
    """Fail closed. Do not expose provider errors, original text or secret configuration."""


def require(ok):
    if not ok:
        raise Unavailable()


def fingerprint(text):
    return sha256(text.encode("utf-8")).hexdigest()


# Go strings.TrimSpace trims Unicode White_Space. Python's default strip
# additionally removes U+001C..U+001F. Never normalize the preserved quotation.
_EDGE_SPACE = ("\t\n\v\f\r \u0085\u00a0\u1680\u2028\u2029\u202f\u205f\u3000"
               + "".join(chr(i) for i in range(0x2000, 0x200b)))


def manual_projection(text):
    trimmed = text.strip(_EDGE_SPACE)
    require(trimmed)
    start = len(text) - len(text.lstrip(_EDGE_SPACE))
    if trimmed == text:
        return text, None
    return trimmed, {"method":"go_trim_space_v1", "start":start, "end":start+len(trimmed),
                     "text_hash":fingerprint(trimmed)}


def verify_chunk(hit, binding):
    source = binding["source"]
    projection = binding.get("projection")
    if projection is None:
        length, expected = source["length"], source["text_hash"]
    else:
        require(projection["method"] == "go_trim_space_v1"
                and 0 <= projection["start"] < projection["end"] <= source["length"])
        length, expected = projection["end"]-projection["start"], projection["text_hash"]
    require(hit["id"] == binding["chunk"] and hit["chunk_type"] == "text"
            and hit["start_at"] == 0 and hit["end_at"] == length
            and len(hit["content"]) == length and fingerprint(hit["content"]) == expected)


@dataclass(frozen=True)
class Source:
    document: str
    generation: str
    scope: str
    access: str
    source_revision: str
    work: str
    edition: str
    asset: str
    file_sha256: str
    revision: str
    revision_checksum: str
    anchor: str
    anchor_hash: str
    text_hash: str
    length: int
    segments: list

    @classmethod
    def checked(cls, document, locator):
        rev = document.document_revision
        asset = rev.asset
        parts = []
        previous = (0, 0)
        for s in locator["segments"]:
            start, end, page = s["start"], s["end"], s["page_number"]
            require(s["document_revision_id"] == str(rev.pk) and s["asset_id"] == str(asset.pk)
                    and s["edition_id"] == str(document.edition_id) and s["validation"] == "verified_text"
                    and s["offset_unit"] == "unicode_code_point" and page > 0 and 0 <= start < end
                    and (page, start) >= previous and end-start == len(s["exact"]))
            previous = (page, end)
            parts.append({k:s[k] for k in ("page_number","printed_label","start","end","node_id","content_hash")})
        require(document.access_status == asset.access_status and parts and document.text and locator["exact"] == document.text
                and "\n".join(s["exact"] for s in locator["segments"]) == document.text
                and locator["document_revision_id"] == str(rev.pk) and locator["asset_id"] == str(asset.pk)
                and locator["edition_id"] == str(asset.edition_id) == str(document.edition_id)
                and locator["work_id"] == str(asset.edition.work_id) and rev.text_checksum and asset.sha256
                and rev.source_checksum == asset.sha256)
        return cls(str(document.pk), str(document.generation_id), document.scope_token, document.access_status,
                   document.source_revision, locator["work_id"], locator["edition_id"], locator["asset_id"],
                   asset.sha256, str(rev.pk), rev.text_checksum, locator["anchor_id"], locator["content_hash"],
                   fingerprint(document.text), len(document.text), parts)


def scope_plan(generation, scopes, access):
    """Reject partial books before fetching page text or contacting an external index."""
    from django.db.models import Count, Q

    require(scopes and len(scopes) <= MAX_SCOPE and access and active_generation() == generation)
    qs = DiscoveryDocument.objects.filter(generation=generation, channel="passages",
        source_type="edition", scope_token__in=scopes)
    groups = list(qs.values("scope_token", "source_id", "edition_id", "source_revision",
        "document_revision_id", "document_revision__text_checksum", "access_status",
        "edition__active_catalog_revision_id").annotate(
            n=Count("pk"), ready=Count("pk", filter=Q(keyword_ready=True)))[:MAX_SCOPE + 1])
    require(len(groups) == len(set(scopes)) and {r["scope_token"] for r in groups} == set(scopes))
    receipts = {r.source_id: r for r in DiscoverySourceState.objects.filter(
        generation=generation, source_type="edition", source_id__in=[g["source_id"] for g in groups])}
    total = 0
    for g in groups:
        r = receipts.get(g["source_id"])
        require(r and r.coverage_verified_at and r.indexed_at and not r.error
                and g["source_id"] == g["edition_id"] and r.source_revision == g["source_revision"]
                and r.document_revision_id == g["document_revision_id"]
                and r.catalog_revision_id == g["edition__active_catalog_revision_id"]
                and r.indexed_text_checksum == g["document_revision__text_checksum"]
                and r.indexed_access_status == g["access_status"] == "public" and "public" in access
                and r.completed_count == r.expected_count == r.keyword_count == g["n"] == g["ready"])
        total += g["n"]
    require(0 < total <= MAX_PILOT)
    plan = list(qs.order_by("scope_token", "pk").values_list("pk", "scope_token")[:MAX_PILOT + 1])
    require(len(plan) == total)
    return plan


def approved(generation, scopes, access, filters, *, sample=None):
    """All eligible documents or none. A bounded sample is allowed only in the offline harness."""
    require(generation.status == "active" and scopes and access and len(scopes) <= MAX_SCOPE)
    require(active_generation() == generation)
    require(not any(filters.get(k) for k in ("authors","languages","search_scope")))
    if sample is None:
        plan = scope_plan(generation, scopes, access)
        out = {}
        for i in range(0, len(plan), BATCH):
            batch = plan[i:i+BATCH]
            out.update(approved(generation, list({t for _, t in batch}), access, filters,
                                sample=[key for key, _ in batch]))
        require(len(out) == len(plan))
        return out
    require(0 < len(sample) <= MAX_SCOPE)
    qs = DiscoveryDocument.objects.filter(generation=generation, channel="passages", source_type="edition",
            scope_token__in=scopes, access_status__in=access, pk__in=sample
            ).select_related("document_revision__asset__edition")
    docs = {str(d.pk): d for d in qs}
    require({d.scope_token for d in docs.values()} == set(scopes))
    require(len(sample) == len(docs) and set(map(str, sample)) == set(docs))
    require(all(d.keyword_ready and d.document_revision_id for d in docs.values()))
    rows = validate_discovery_results("passages", [{"id":i,"source_revision":d.source_revision}
        for i,d in docs.items()], access, filters=filters)
    locators = current_source_locators(attach_locators(rows), access)
    require(len(rows) == len(docs))
    out = {}
    for row in rows:
        key = str(row["id"])
        loc = locators.get(row["anchor_id"])
        require(loc and row["text"] == docs[key].text)
        out[key] = (Source.checked(docs[key],loc),row["text"])
    return out


def revalidate_public(sources, generation):
    scopes = list({s.scope for s, _ in sources.values()})
    fresh = approved(generation, scopes, ["public"], {}, sample=list(sources))
    require(fresh == sources)


class Standard:
    def __init__(self, kb, headers, *, transport=None):
        self.kb = str(UUID(kb))
        self.headers = headers
        self.transport = transport

    def request(self, method, path, **kwargs):
        require(not path.startswith("/") and ":" not in path and ".." not in path)
        with httpx.Client(base_url=ORIGIN, headers=self.headers, transport=self.transport,
                          trust_env=False, follow_redirects=False, timeout=httpx.Timeout(8,connect=1)) as client:
            r = client.request(method,path,**kwargs)
            require(r.status_code in (200,201,202))
            body = r.json()
            require(body.get("success") is True and "data" in body)
            return body

    def search(self, query, by_knowledge, limit, *, vector=None, mode="hybrid"):
        require(0 < len(by_knowledge) <= MAX_PILOT and mode in ("keyword","vector","hybrid"))
        params = dict(query_text=query, knowledge_ids=list(by_knowledge), match_count=min(120,limit),
                      disable_keywords_match=mode=="vector", disable_vector_match=mode=="keyword")
        if mode!="keyword":
            require(vector and len(vector)==384)
            params["query_embedding"] = vector
        hits = self.request("POST",f"knowledge-bases/{self.kb}/hybrid-search",json=params)["data"]
        require(isinstance(hits,list) and len(hits)<=params["match_count"])
        refs = []
        seen = set()
        for hit in hits:
            require(hit["knowledge_id"] not in seen)
            seen.add(hit["knowledge_id"])
            binding = by_knowledge.get(hit["knowledge_id"])
            require(binding)
            verify_chunk(hit, binding)
            source = binding["source"]
            refs.append({"id":source["document"], "source_revision":source["source_revision"]})
        return refs


def bind(sources, manifest, generation):
    require(manifest["version"]==1 and manifest["generation"]==str(generation.pk)
            and manifest["model"]==generation.config_snapshot["embedding_artifact"])
    require(not manifest.get("pending") and str(UUID(manifest["kb"])) == manifest["kb"])
    ready = {}
    chunks = set()
    for key,(source,text) in sources.items():
        row = manifest["bindings"][key]
        require(row.get("projection") == manual_projection(text)[1])
        knowledge = str(UUID(row["knowledge"]))
        require(knowledge == row["knowledge"] and knowledge not in ready
                and row["chunk"] and row["chunk"] not in chunks
                and source.document == key and source.generation == str(generation.pk)
                and source.text_hash == fingerprint(text) and row["source"] == asdict(source))
        ready[knowledge] = row
        chunks.add(row["chunk"])
    return ready


def query_vector(context, generation, query):
    from catalog.services.discovery_projection import query_embedding
    identity = generation.config_snapshot["embedding_artifact"]
    require(identity and generation.dimensions==384)
    return query_embedding(context, identity, 384, query, embed_texts)


def preflight_sources(generation, scopes, access, filters, staged):
    """Reconcile every allowed ID and its live fingerprint; expand page objects only for hits."""
    from catalog.models import EvidenceAnchor, KnowledgeLegacyMapping
    from catalog.services.publication_eligibility import active_document_revision_q, current_retrieval_source_q
    from catalog.services.discovery_projection import current_scopes

    require(scopes and not any(filters.get(k) for k in ("authors", "languages", "search_scope")))
    plan = scope_plan(generation, scopes, access)
    require(set(scopes) <= set(current_scopes("passages", access, filters)))
    keys = {str(pk): scope for pk, scope in plan}
    require(keys.keys() <= staged.keys())
    # Only accept explicit, current document bindings. A legacy span-only
    # mapping can still be resolved by the original STL path.
    mapped = {str(k): v for k, v in KnowledgeLegacyMapping.objects.filter(
        source_type="discovery_document", source_id__in=keys, target_type="anchor",
        quality="verified_text").values_list("source_id", "target_id")}
    require(mapped.keys() == keys.keys())
    anchors = {k: (str(rev), digest) for k, rev, digest in EvidenceAnchor.objects.filter(
        active_document_revision_q(revision_prefix="document_revision"),
        current_retrieval_source_q(asset_prefix="document_revision__asset", access_statuses=["public"]),
        pk__in=mapped.values(), validation="verified_text"
        ).values_list("pk", "document_revision_id", "content_hash")}
    docs = DiscoveryDocument.objects.filter(generation=generation, id__in=keys,
        channel="passages", access_status="public", keyword_ready=True).values(
            "id", "scope_token", "source_revision", "edition_id", "edition__work_id", "text",
            "document_revision_id", "document_revision__text_checksum", "document_revision__source_checksum",
            "document_revision__asset_id", "document_revision__asset__sha256")
    sources = {}
    for d in docs.iterator(chunk_size=BATCH):
        key = str(d["id"])
        src = Source(**staged[key])
        anchor = mapped[key]
        require(src.document == key and src.generation == str(generation.pk)
                and src.text_hash == fingerprint(d["text"])
                and src.anchor == str(anchor) and anchors.get(anchor) == (src.revision, src.anchor_hash)
                and src.edition == str(d["edition_id"]) and src.work == str(d["edition__work_id"])
                and src.asset == str(d["document_revision__asset_id"])
                and src.file_sha256 == d["document_revision__asset__sha256"] == d["document_revision__source_checksum"]
                and src.source_revision == d["source_revision"] and src.scope == keys[key] == d["scope_token"]
                and src.revision_checksum == d["document_revision__text_checksum"]
                and src.revision == str(d["document_revision_id"]) and src.access == "public"
                and src.length == len(d["text"]))
        sources[key] = (src, d["text"])
    require(keys.keys() == sources.keys())
    return sources


def checked_bindings(generation, scopes, access, filters, manifest):
    staged = {k: v["source"] for k, v in manifest["bindings"].items()}
    sources = preflight_sources(generation, scopes, access, filters, staged)
    return bind(sources, manifest, generation)


def verify_hits(generation, access, filters, manifest, refs):
    ids = list(dict.fromkeys(ref["id"] for ref in refs))
    sources = {}
    for i in range(0, len(ids), BATCH):
        part = ids[i:i+BATCH]
        scopes = {manifest["bindings"][key]["source"]["scope"] for key in part}
        fresh = approved(generation, list(scopes), access, filters, sample=part)
        bind(fresh, manifest, generation)
        sources.update(fresh)
    return sources


def _explicit_quote(query):
    raw = query.strip()
    if len(raw) > 2 and (raw[0], raw[-1]) in (('"','"'), ('“','”')):
        value = raw[1:-1]
        if value.strip() and raw[0] not in value and raw[-1] not in value:
            return value
    return None


def _literal_refs(sources, literal, limit):
    """Only for bounded, explicitly quoted searches. Keep original code points."""
    matches = []
    for source,text in sources.values():
        if literal in text:
            first = source.segments[0]
            matches.append((source.edition, first["page_number"], first["start"], source.document,
                            source.source_revision))
    return [{"id":key, "source_revision":revision}
            for _,_,_,key,revision in sorted(matches)[:limit]]


def scoped_candidates(client, manifest, query, generation, scopes, access, filters, context, limit, *, experience=False, condition_recall=None):
    """Execute the same read path for a provisioned provider or an isolated in-memory pilot.

    Only internal callers supply a client. No credential or client enters the
    query, its serialized context, result, or the source binding manifest.
    """
    require(manifest["kb"] == client.kb)
    require(set(scopes or ()) <= {row["source"]["scope"] for row in manifest["bindings"].values()})
    require(0 < limit <= 300)
    literal = _explicit_quote(query)
    dense, support = [], []
    if literal is not None:
        # Preflight already verifies every text in the small public pilot. A
        # document-filtered OR search can drop an exact quote before ranking.
        # Never widen the authorized scope or approximate an absent quotation.
        staged = {k:row["source"] for k,row in manifest["bindings"].items()}
        originals = preflight_sources(generation,scopes,access,filters,staged)
        bind(originals,manifest,generation)
        sparse = _literal_refs(originals,literal,limit)
        require(sparse)  # inconclusive (e.g. chunk boundary): use the legacy fallback
        index_uid = "stl-literal:" + str(generation.pk)
    else:
        staged = {k:row["source"] for k,row in manifest["bindings"].items()}
        originals = preflight_sources(generation, scopes, access, filters, staged)
        bindings = bind(originals, manifest, generation)
        if experience is True:
            from .experience import eligible, supporting_refs
            if eligible(query, filters):
                support = supporting_refs(query, originals, limit)
        sparse = client.search(query,bindings,limit,mode="keyword")
        if not filters.get("_keyword_only"):
            parts = ()
            if (condition_recall in ("tail", "clauses") and not experience and len(scopes) == 1
                    and 20 <= limit <= 120):
                from .condition_recall import split_conditions
                parts = split_conditions(query, filters)
            width = max(limit, 100) if parts else limit
            dense = client.search(query,bindings,width,vector=query_vector(context,generation,query),mode="vector")
            if parts:
                from .condition_recall import propose
                from catalog.services.discovery_projection import DiscoveryIndexError
                try:
                    support = propose(condition_recall, parts, dense, generation, originals, context)
                except DiscoveryIndexError as exc:
                    raise Unavailable() from exc
                dense = dense[:limit]
        index_uid = "weknora:" + client.kb
    # Direct Discovery consumers expect the same hydrated publication snapshot
    # as the legacy path, even without retrieval.search's second permission check.
    refs = sparse + dense + support
    sources = verify_hits(generation, access, filters, manifest, refs)
    current = validate_discovery_results("passages", refs, access, filters=filters)
    rows = {row["id"]: row for row in current}
    require(set(rows) == {ref["id"] for ref in refs})
    for key, row in rows.items():
        require(row["text"] == sources[key][1])
        require(literal is None or literal in row["text"])
    output = {"sparse": [rows[ref["id"]] for ref in sparse],
              "dense": [rows[ref["id"]] for ref in dense],
              "index_uid": index_uid}
    if support:
        output["contextual"] = [rows[ref["id"]] for ref in support]
    return output


def candidates(query, generation, scopes, access, filters, context, limit, config):
    """Run separate raw channels. Existing STL performs their only fusion and rerank."""
    try:
        manifest = json.loads(Path(config["manifest"]).read_text())
        require(config["read_key"])
        client = Standard(config["kb"], {"X-API-Key":config["read_key"]})
        return scoped_candidates(client, manifest, query, generation, scopes, access, filters, context,
                                 limit, experience=config.get("experience") is True,
                                 condition_recall=config.get("condition_recall"))
    except (Unavailable,ValidationError,KeyError,ValueError,AttributeError,TypeError,OSError,
            DiscoveryInferenceError,httpx.HTTPError) as exc:
        raise Unavailable() from exc

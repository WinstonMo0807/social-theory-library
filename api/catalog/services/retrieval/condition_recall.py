"""Opt-in, single-public-edition admission from ONE wider Standard dense response."""
import re
from urllib.parse import urlsplit

from django.conf import settings

from .experience import eligible
from .weknora import require


def split_conditions(query, filters):
    """Use only the reader's wording. Leave ambiguous boundaries and quotes alone."""
    if not eligible(query, filters) or any(c in query for c in "「」『』‘’"):
        return ()
    parts = tuple(s.strip() for s in re.split(r"[，；;。！？\n]|(?<!\d),(?!\d)", query) if s.strip())
    if not 2 <= len(parts) <= 4 or any(len(s) < 3 for s in parts):
        return ()
    return tuple(dict.fromkeys(parts)) if len(set(parts)) > 1 else ()


def vectors_for_hits(generation, refs, originals):
    """Temporary migration bridge. Fetch by checked identity, never search another index."""
    from catalog.discovery_index_models import DiscoveryDocument
    from catalog.services.discovery_indexing import _valid_cached_vector
    from catalog.services.discovery_projection import active_generation, meili, verify_generation_index

    require(0 < len(refs) <= 100 and active_generation() == generation)
    require(all(urlsplit(url).hostname in {"localhost","127.0.0.1","::1"}
                for url in (settings.MEILISEARCH_URL, settings.DISCOVERY_INFERENCE_URL)))
    keys = [r["id"] for r in refs]
    require(len(set(keys)) == len(keys) and set(keys) <= originals.keys())
    require(all(originals[k][0].access == "public" and originals[k][0].generation == str(generation.pk)
                for k in keys))
    require(len({originals[k][0].scope for k in keys}) == 1)
    require(all(r["source_revision"] == originals[r["id"]][0].source_revision for r in refs))
    verify_generation_index(generation)
    docs = DiscoveryDocument.objects.filter(generation=generation, pk__in=keys, channel="passages",
        source_type="edition", access_status="public", vector_ready=True, keyword_ready=True)
    fields = ["id","input_hash","scope_token","source_revision","access_status","channel","source_type"]
    expected = {str(d["id"]): {f:str(d[f]) for f in fields} for d in docs.values(*fields)}
    require(expected.keys() == set(keys))
    for k, row in expected.items():
        source = originals[k][0]
        require(row["input_hash"] and (row["scope_token"],row["source_revision"]) ==
                (source.scope, source.source_revision))
    payload = meili("POST", f"/indexes/{generation.uid}/documents/fetch",
                    dict(ids=keys, fields=fields+["_vectors"], retrieveVectors=True, limit=len(keys)))
    vectors = {}
    for row in payload["results"]:
        key = row["id"]
        require(key in expected and key not in vectors and all(row[f] == expected[key][f] for f in fields))
        v = _valid_cached_vector(row["_vectors"]["discovery"], generation.dimensions)
        require(v is not None)
        vectors[key] = v
    require(vectors.keys() == set(keys) and active_generation() == generation)
    return vectors


def balanced(refs, vectors, clauses):
    """Minimize the worst clause rank, then sum of ranks. Stable ties use whole-query order."""
    require(2 <= len(clauses) <= 4)
    ranks = {r["id"]:[] for r in refs}
    require(len(ranks) == len(refs) and ranks.keys() == vectors.keys())
    for clause in clauses:
        similarities = {k:sum(x*y for x,y in zip(v, clause, strict=True)) for k,v in vectors.items()}
        previous, rank = None, 0
        # Duplicate scores share one rank and cannot push the next distinct value down.
        for k in sorted(ranks, key=similarities.get, reverse=True):
            if similarities[k] != previous:
                previous, rank = similarities[k], rank + 1
            ranks[k].append(rank)
    return sorted(refs, key=lambda r:(max(ranks[r["id"]]), sum(ranks[r["id"]])))


def propose(mode, parts, dense, generation, originals, context):
    """The first 20 already compete through normal fusion. Only propose unseen dense ranks."""
    from catalog.services.discovery_inference import embed_texts

    tail = dense[20:100]
    if mode == "tail" or not tail:
        return tail[:8]
    require(mode == "clauses" and 2 <= len(parts) <= 4)
    vectors = vectors_for_hits(generation, tail, originals)
    identity = generation.config_snapshot["embedding_artifact"]
    cache = context.setdefault("vectors", {})
    keys = [(identity, generation.dimensions, p) for p in parts]
    missing = [key for key in keys if key not in cache]
    if missing:
        response = embed_texts([k[2] for k in missing], kind="query", expected_artifact=identity,
                               expected_dimensions=generation.dimensions)
        cache.update(zip(missing, response["vectors"], strict=True))
    return balanced(tail, vectors, [cache[k] for k in keys])[:8]

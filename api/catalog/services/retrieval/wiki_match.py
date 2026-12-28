"""Bounded search over published titles, questions, prose and explicit citations."""
import json
from uuid import UUID

from django.db import connections

from django.db.models import Case, IntegerField, Q, Value, When

from .budget import query_key
from .section_recall import terms

# These words alone say little about the object of a question.
FILLER = frozenset("为什么 为什 什么 怎么 如何 为何 一个 有些 时候 是否 可以 如果 这个 这种 可能 他们 这样 还是 没有 the and how what why".split())


def probes(query):
    words = [word for word in terms(query) if word not in FILLER]
    if len(words) > 12:
        words = [words[i * (len(words) - 1) // 11] for i in range(12)]
    return tuple(words)


def block_score(query, words, title, block):
    from catalog.services.editorial_blocks import block_references
    try:
        anchor = str(UUID(query))
    except ValueError:
        anchor = None
    if anchor:
        return 100 if any(ref["type"] == "anchor" and str(ref["id"]) == anchor
                          for ref in block_references(block)) else 0
    text = query_key(str(block.get("text") or ""))
    title = query_key(title)
    if query and query in text:
        return 80
    if query and query in title:
        return 60
    # Do not count references, mark attributes or neighbouring blocks as prose.
    # Sampling bounds the SQL expression only. A second relevant word can
    # fall between sampled bigrams even in a short natural-language question.
    full = set(terms(query)).difference(FILLER)
    common = full.intersection(terms(text))
    if not common:
        return 0
    overlap = common | full.intersection(terms(title))
    return len(common) + len(overlap) if len(overlap) >= 2 else 0


def ranked_blocks(pages, query, metadata):
    query = query_key(query)
    if not query:
        return []
    words = probes(query)
    sqlite = connections[pages.db].vendor == "sqlite"

    def match(value):
        result = Q(title__icontains=value) | Q(body_blocks__icontains=value)
        # Django's SQLite JSON representation stores escaped non-ASCII prose.
        # PostgreSQL JSONB already exposes the characters via its text cast.
        if sqlite and not value.isascii():
            result |= Q(body_blocks__icontains=json.dumps(value, ensure_ascii=True)[1:-1])
        return result

    def weight(predicate, n):
        return Case(When(predicate, then=Value(n)), default=Value(0), output_field=IntegerField())

    predicate = match(query)
    score = weight(predicate, 32)
    if len(words) > 1:
        for token in words:
            predicate |= match(token)
            score += weight(match(token), 1)
    candidates = list(pages.filter(predicate).annotate(
        match_score=score).order_by("-match_score", "id")[:31])
    metadata.update(truncated=len(candidates) > 30, pages_scanned=min(len(candidates), 30))
    ranked = []
    for page in candidates[:30]:
        for block in page.body_blocks:
            if not isinstance(block, dict) or not block.get("id"):
                continue
            rank = block_score(query, words, page.title, block)
            if rank:
                ranked.append((rank, page, block))
    metadata["truncated"] |= len(ranked) > 120
    ranked.sort(key=lambda item: -item[0])
    return [(page, block) for _, page, block in ranked[:120]]

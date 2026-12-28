"""Optional recall for questions about situations in a bounded, verified public edition.

No query rewriting, new embeddings or generated sources. These matches can earn a
place in the existing rerank pool. They are never a second vote for a passage.
"""
from collections import Counter
from itertools import zip_longest
from math import log
from unicodedata import normalize

from .ranking import seats
from .section_recall import terms


def eligible(query, filters):
    stripped = query.strip()
    return (0 < len(stripped) <= 512 and not any(c in query for c in '"“”')
            and not any(filters.get(k) for k in ("_baseline", "_keyword_only", "search_scope",
                                                  "authors", "languages"))
            and any("\u3400" <= c <= "\u9fff" for c in stripped)
            and (stripped.endswith(("?", "？")) or any(c in stripped for c in "，；,;")))


def verified_terms(branches):
    return {r["query"].strip() for r in branches
            if r.get("branch_type") in {"canonical_equivalent","verified_translation","verified_alias"}
            and r.get("effective_trust_level") in {"authoritative","verified"}
            and r.get("displayable") is True and r.get("ambiguous") is False
            and isinstance(r.get("query"), str) and 2 <= len(r["query"].strip()) <= 120}


def features(text):
    from catalog.services.semantic_search import STOP_WORDS

    value = normalize("NFKC", text).casefold()
    return (set(terms(value)) - STOP_WORDS) | {c for c in value if "\u3400" <= c <= "\u9fff"}


def supporting_refs(query, sources, limit):
    """Use within-scope document frequencies. Repeated generic words add no votes."""
    from catalog.services.semantic_search_v2 import _normalized_term_occurs
    from .deep_pipeline import _query_variants

    branches, _ = _query_variants(query)
    equivalents = verified_terms(branches)
    wanted = features(query)
    matches = {}
    frequency = Counter()
    for key, (_, text) in sources.items():
        common = wanted & features(text)
        if equivalents:
            folded = normalize("NFKC", text).casefold()
            common.update(word for word in equivalents if _normalized_term_occurs(folded, word))
        if common:
            matches[key] = common
            frequency.update(common)
    weights = {term:len(term)*log((1+len(sources))/(1+n)) for term,n in frequency.items()}
    scores = {key:sum(weights[t] for t in sorted(shared)) for key,shared in matches.items()
              if len(shared) >= 2 or shared & equivalents}
    ordered = sorted((key for key in scores if scores[key] > 0),key=lambda k:(-scores[k], k))
    return [{"id":key,"source_revision":sources[key][0].source_revision}
            for key in ordered[:min(limit,32)]]


def admit(base, lexical, dense, support, limit):
    """Preserve original lexical and semantic leads and reserve only existing seats."""
    if limit < 8 or not support:
        return base
    offers = [r for group in zip_longest(lexical[:8],dense[:8],support[:8]) for r in group if r]
    return seats(base, offers, limit=min(limit,32))[0]

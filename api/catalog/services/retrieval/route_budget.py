"""Protect promotions already inside the primary budget during first-pass admission."""
from .budget import evidence_key
from .route_documents import admit as original_admit


def reserve(primary, leads, limit):
    """Make room for novel leads without dropping a promoted tail original.

    The caller has already decided which leads earned seats. Only move
    threatened originals, only within the charged prefix. The rerank order
    remains the result of compete(). Evidence outside the prefix is still
    an auxiliary debit, even if it was present further down in primary.
    """
    prefix = primary[:limit]
    keys = [evidence_key(r) for r in prefix]
    promoted = {evidence_key(r) for r in leads}
    novel = len(promoted.difference(keys))
    cutoff = max(0, limit - novel)
    threatened = [i for i in range(cutoff, len(keys)) if keys[i] in promoted]
    if not threatened:
        return primary, ()
    keep = [r for i, r in enumerate(prefix) if keys[i] in promoted]
    others = [r for i, r in enumerate(prefix) if keys[i] not in promoted]
    return [*keep, *others, *primary[limit:]], tuple(i + 1 for i in threatened)


def admit(query, primary, offers, budget, charge, *, limit, rerank_limit, audit=None):
    def protected(request, originals, leads, size, seats):
        arranged, ranks = reserve(originals, leads, size)
        if audit is not None:
            audit(dict(limit=size, total=len(originals), leads=len(leads), protected=list(ranks)))
        return charge(request, arranged, leads, size, seats)

    return original_admit(query, primary, offers, budget, protected, limit=limit,
                          rerank_limit=rerank_limit)

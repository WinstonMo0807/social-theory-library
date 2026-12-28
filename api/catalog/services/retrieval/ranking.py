"""Two retrieval families. Auxiliary sources earn a rerank seat, not an RRF vote."""
from .budget import evidence_key, query_key


def unique(rows):
    by_key={}
    for row in rows:
        key=evidence_key(row)
        if key not in by_key:
            by_key[key]=dict(row)
        else:
            previous=by_key[key]
            for field in ('paths','retrieved_via','knowledge_assertion_ids'):
                values=list(previous.get(field) or [])
                for item in row.get(field) or []:
                    if item not in values: values.append(item)
                if values: previous[field]=values[:12]
    return list(by_key.values())


def rrf(branches):
    scores,rows={},{}
    for candidates,weight in branches:
        for rank,row in enumerate(unique(candidates),1):
            key=evidence_key(row)
            rows.setdefault(key,row)
            scores[key]=scores.get(key,0)+weight/(60+rank)
    return [rows[key] for key in sorted(rows,key=lambda key:(-scores[key],key))]


def family(original,explorations):
    original=unique(original)
    lists={tuple(evidence_key(r) for r in original)}
    queries=set(); extra=[]
    for query,rows in explorations:
        normalized=query_key(query)
        if not normalized or normalized in queries: continue
        queries.add(normalized)
        rows=unique(rows); signature=tuple(evidence_key(r) for r in rows)
        if not rows or signature in lists: continue
        lists.add(signature);extra.append(rows)
        if len(extra)==3: break
    if not extra: return original
    return rrf([(original,.5),*((rows,.5/len(extra)) for rows in extra)])


def fuse(lexical,dense):
    output=rrf([(lexical,1),(dense,1)])
    ranks={name:{evidence_key(row):i for i,row in enumerate(rows,1)}
        for name,rows in (('lexical',lexical),('dense',dense))}
    return [{**row,'family_ranks':{name:rank[evidence_key(row)] for name,rank in ranks.items() if evidence_key(row) in rank}} for row in output]


def seats(base, auxiliary, limit=32):
    """Only leads outside the original top K compete for the eight seats."""
    limit = max(0, limit)
    base, auxiliary = unique(base), unique(auxiliary)
    head = [evidence_key(row) for row in base[:limit]]
    reserved = set(head)
    extra = [key for row in auxiliary if (key := evidence_key(row)) not in reserved][:min(limit, 8)]
    # Merge provenance on the canonical row before splitting the pool and tail.
    merged = {evidence_key(row): row for row in unique([*base, *auxiliary])}
    order = head[:limit - len(extra)] + extra
    pool = [merged.pop(key) for key in order]
    return pool + list(merged.values()), len(pool)

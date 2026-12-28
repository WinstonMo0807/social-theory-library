"""D2 rerank admission for revalidated original passages, with a separate reading list."""
from .ranking import unique
from .budget import evidence_key


def protected_candidates(primary, leads, *, limit=32, supplemental=8, literal=False):
    """Keep all existing scorers busy on originals. Fill only genuine vacancies.

    With a saturated pool, additional targets remain accessible for context
    without treating a draft link as a competing relevance score.
    """
    if not (0<=limit<=32 and 0<=supplemental<=20):
        raise ValueError("invalid budget")
    originals=unique(primary)
    original_keys=[evidence_key(r) for r in originals[:limit]]
    pending=[] if literal else unique(leads)
    merged={evidence_key(r):r for r in unique([*originals,*pending])}
    reserved=set(original_keys)
    extras=[evidence_key(r) for r in pending if evidence_key(r) not in reserved]
    spare=min(limit-len(original_keys),supplemental,len(extras))
    order=original_keys+extras[:spare]
    return dict(pool=[merged[k] for k in order],
                context=[merged[k] for k in extras[spare:supplemental]],
                unscored=[merged[evidence_key(r)] for r in originals[limit:]],
                admitted=spare,prior=len(original_keys),deferred=len(extras)-spare)


def current_support(query, base, nodes, *, allowed, terms, literal=False):
    """Attach only current evidence paths, never insert generated prose into original text."""
    from .wiki_match import probes
    from .section_recall import terms as tokenize

    query_words=set(probes(query))
    wanted=set(terms)
    index={}
    if not literal:
        for row in nodes:
            if row["state"] not in ("machine_candidate","reviewed") or row.get("owner") is not None:
                continue
            if row.get("review_flags") or row.get("voice")=="未明":
                continue
            term=row.get("term","")
            if not term or (term not in wanted and term not in query):
                continue
            overlap=query_words & set(tokenize(row["question"]+" "+row["statement"]))
            if not overlap:
                continue
            if any((p["edition"],p["rev"],p["revision"]) not in allowed or
                   row.get("edition",p["edition"])!=p["edition"]
                   for p in (e["ref"] for e in row["evidence"])):
                continue
            for evidence in row["evidence"]:
                proof=evidence["ref"]
                for s in proof["segments"]:
                    p=(proof["edition"],proof["rev"],s["page_number"])
                    index.setdefault(p,[]).append((s,row["id"],evidence["role"]))
    supported={}
    for key,ref in base.items():
        links=set()
        for part in ref["segments"]:
            p=(ref["edition"],ref["revision"],part["page_number"])
            for seg,unit,role in index.get(p,()):
                if part["start"]<=seg["start"]<seg["end"]<=part["end"]:
                    links.add((unit,role))
        if links:
            supported[key]=sorted(links)
    return supported


def reorder_evidence(query, ranked, refs, nodes, allowed, *, literal=False, reserves=()):
    """Matched-budget experimental arm. Apply evidence features only after original scoring.

    A review flag disqualifies a feature but never disqualifies the underlying
    original. No points for number of links, lexical mention alone, or popularity.
    """
    from ..academic_reading import ensure
    if not ranked or literal or query.lstrip().startswith(('"','“')):
        return list(ranked),{}
    ensure(len(set(ranked))==len(ranked) and set(ranked)<=refs.keys(),"unknown_passage")
    by_id={r["id"]:r for r in nodes}
    ensure(len(by_id)==len(nodes),"duplicate_unit")
    candidates=list(dict.fromkeys([*ranked,*reserves]))
    ensure(set(candidates)<=refs.keys() and len(candidates)<=52,"unknown_reserve")
    links=current_support(query,{k:refs[k] for k in candidates},nodes,allowed=allowed,terms=())
    relevance={}
    import re
    kinds=set()
    if re.search("界定|定义|含义|区分|区别|用法|何谓",query):
        kinds.update(["概念界定","概念辨析"])
    if re.search("为什么|何以|如何解释|过程|机制|论据",query):
        kinds.update(["解释过程","理论命题","论证依据"])
    if re.search("条件|适用|限度|限制|例外|反例|范围",query):
        kinds.update(["理论限定","理论前提"])
    if re.search("批评|反对|争论|反驳|回应",query):
        kinds.add("学术批评")
    for key,paths in links.items():
        matched=[uid for uid,role in paths if role!="context" and by_id[uid]["kind"] in kinds]
        if matched:
            relevance[key]=matched
    # Preserve every edition's position. Test passage selection independently
    # from book discovery, with the first original always available as ranked.
    from collections import defaultdict
    seats=defaultdict(list)
    for i,key in enumerate(ranked):
        if i:
            seats[refs[key]["edition"],refs[key]["revision"]].append(i)
    out=list(ranked)
    for source,positions in seats.items():
        options=[ranked[i] for i in positions]
        options.extend(k for k in candidates if k not in ranked and k in relevance and
                       (refs[k]["edition"],refs[k]["revision"])==source)
        ordered=sorted(options,key=lambda k:k not in relevance)
        for i,key in zip(positions,ordered[:len(positions)],strict=True):
            out[i]=key
    return out,links

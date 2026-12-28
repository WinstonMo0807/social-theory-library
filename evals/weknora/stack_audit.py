"""Offline attribution and review grouping. The answer key is not used to rank or make drafts."""
from collections import Counter
from math import ceil


def require(value):
    if not value:
        raise ValueError("invalid or incomplete comparison")


def hit_keys(targets, route, depth):
    require(targets and targets.keys() == route.keys() and depth > 0)
    hits = set()
    for key, ids in route.items():
        require(targets[key] and len(ids) == len(set(ids)))
        if set(targets[key]).intersection(ids[:depth]):
            hits.add(key)
    return hits


def paired(targets, first, second, depth):
    old = hit_keys(targets, first, depth)
    new = hit_keys(targets, second, depth)
    return dict(both=len(old & new), lost=len(old-new), gained=len(new-old),
                neither=len(targets)-len(old|new))


def table(targets, routes, contrasts):
    """Do not merge a literal control or another wording into the denominator."""
    return {
        "n":len(targets),
        "hits":{name:{str(depth):len(hit_keys(targets,route,depth)) for depth in (1,3,10,20)}
                for name,route in routes.items()},
        "pairs":{a+"__to__"+b:{str(d):paired(targets,routes[a],routes[b],d) for d in (3,10,20)}
                 for a,b in contrasts},
    }


def milliseconds(values):
    """Nearest rank, including cold requests."""
    times = sorted(values)
    require(times and times[0] >= 0)
    return dict(n=len(times),p50=times[ceil(len(times)*.5)-1],p95=times[ceil(len(times)*.95)-1])


def check_record(row, sources, offered):
    require(row["status"] == "ok" and row["calls"] == 1 and not row.get("warnings")
            and not row.get("clipped") and not row.get("truncated")
            and not row.get("sections") and not row.get("auxiliary"))
    entrants, final = row["pre"], row["ids"]
    require(0 < len(entrants) == len(set(entrants)) == row["scored"] == row["windows"] <= 32)
    require(set(entrants) <= offered <= sources.keys())
    require(len(final) == len(set(final)) == min(20,len(entrants)) and set(final) <= set(entrants))
    if "ranked" in row:
        require(len(row["ranked"]) == len(entrants) and set(row["ranked"]) == set(entrants))


def group_for_review(pairs):
    """One physical check per exact source. Every question retains an independent judgment.

    These are work lists, not verification decisions. Always resolve live locators
    via review_queue.resolve_for_review before showing a passage or using a check.
    """
    grouped = {}
    for question,ref in pairs:
        require(question and all(ref.get(k) for k in ("edition","revision","anchor","segments","content_hash")))
        anchor = ref["anchor"]
        row = grouped.setdefault(anchor,dict(reference=dict(ref), questions=set()))
        require(row["reference"] == ref)
        row["questions"].add(question)
    result = []
    for anchor,row in sorted(grouped.items()):
        result.append(dict(reference=row["reference"], page_checked=None, quote_checked=None,
                           check_seconds=None, judgments=[
                               dict(question=q, relevance=None, speaker=None, stance=None,
                                    conditions=None, review_seconds=None)
                               for q in sorted(row["questions"])]))
    return result


def review_stats(grouped):
    counts = Counter(len(row["judgments"]) for row in grouped)
    return dict(locations=len(grouped), question_location_pairs=sum(n*v for n,v in counts.items()),
                reused_locations=sum(v for n,v in counts.items() if n > 1),
                cross_page=sum(len({s[0] for s in r["reference"]["segments"]}) > 1 for r in grouped),
                human_grades=0, minutes_saved=None)


def review_drafts(bundle, sources, receipt, generation, check):
    """Exercise the existing wiki_draft writer *in memory* on one question at a time.

    Require every dependency, keep author/stance/conditions open, do not send
    queries or suggested interpretations to the technical Wiki. Does not call
    any API that creates, archives or changes a page.
    """
    from collections import defaultdict
    from catalog.services.retrieval.weknora_study import wiki_draft
    from catalog.services.retrieval.weknora_wiki import _current

    by_anchor = {src.anchor:key for key,(src,_) in sources.items()}
    require(len(by_anchor) == len(sources))
    by_question = defaultdict(list)
    for row in bundle:
        ref = row["reference"]
        key = by_anchor[ref["anchor"]]
        src, _ = sources[key]
        require(src.access == "public" and ref["content_hash"] == src.anchor_hash
                and ref["edition"] == src.edition and ref["revision"] == src.revision
                and ref["segments"] == [[s["page_number"],s["start"],s["end"]] for s in src.segments])
        for pair in row["judgments"]:
            by_question[pair["question"]].append(key)
    for query, keys in sorted(by_question.items()):
        require(len(set(keys)) == len(keys))
        for start in range(0,len(keys),12):
            check()
            batch = {k:sources[k] for k in keys[start:start+12]}
            page = wiki_draft("experience",batch,receipt,generation)
            check()
            meta = page["page_metadata"]
            require(page["status"] == "draft" and not meta.get("assertions"))
            verified = _current(meta)
            require(set(verified) == {s.anchor for s,_ in batch.values()})
            for src, text in batch.values():
                require(verified[src.anchor]["exact"] == text)
            check()
            yield query, page


def budget_profile(targets, admitted):
    """Candidate survival only. Does not predict a smaller batch's output ordering or latency."""
    return {str(depth):dict(retained=len(hit_keys(targets, admitted, depth)),
                            inputs=sum(min(len(ids), depth) for ids in admitted.values()))
            for depth in (8,16,24,32)}

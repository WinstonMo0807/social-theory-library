"""Count lost source intervals, not just document IDs. Only for revalidated frozen panels.

None of these counts is a relevance label. Do not join fragments into quotations,
expose the masked rankings to reviewers or feed these measurements into ranking.
"""
from collections import Counter, defaultdict

from catalog.services.academic_reading import ensure
from catalog.services.research.unseen_sources import uncovered, union


def intervals(locators, *, proofs=False):
    """One key per physical page of the exact file and text revision."""
    parts = defaultdict(list)
    for ref in locators:
        revision = ref["rev"] if proofs else ref["revision"]
        source = ref["edition"], ref["asset"], revision
        ensure(all(source) and ref["segments"], "missing_source")
        for part in ref["segments"]:
            n, start, end = (part[k] for k in ("page_number", "start", "end"))
            ensure(type(n) is int and n > 0 and type(start) is type(end) is int
                   and 0 <= start < end and part["content_hash"], "invalid_source_interval")
            parts[(*source, n)].append((start, end))
    # Page lengths and hashes were checked by verified() or the book reader.
    return {page: union(spans, max(b for _, b in spans)) for page, spans in parts.items()}


def subtract(left, right):
    out = defaultdict(list)
    spans = ((page, a, b) for page, rows in left.items() for a, b in rows)
    for run in uncovered(spans, right):
        for page, a, b in run:
            out[page].append([a, b])
    return dict(out)


def length(mask):
    return sum(b-a for spans in mask.values() for a, b in spans)


def compare(refs, before, pool, final, companion):
    """Use distinct codepoints within one question. Count individual window exits separately."""
    ensure(len(set(before)) == len(before) <= 20 and len(set(final)) == len(final) <= 20,
           "invalid_rankings")
    pool = set(pool)
    ensure((set(final) | pool | set(before)) <= refs.keys(), "unbound_rankings")
    target = [intervals([refs[k]]) for k in final]
    end = intervals(refs[k] for k in final)
    middle = intervals(refs[k] for k in pool)
    start = intervals(refs[k] for k in before)
    lost = subtract(start, end)
    # A reranker can return an unranked tail when the charged prefix is short.
    # A skipped window can still survive in the final results.
    early = subtract(lost, middle)
    hints = intervals(companion, proofs=True)
    missing = subtract(lost, hints)
    early_missing = subtract(early, hints)
    added = subtract(end, start)
    totals = Counter(queries=1, skipped=len(set(before)-pool), bypass=len(set(final)-pool),
                     returned=len((set(before)-pool) & set(final)),
                     before_points=length(start), final_points=length(end),
                     lost_points=length(lost), added_points=length(added), early_points=length(early),
                     late_points=length(lost)-length(early), remaining_points=length(missing),
                     early_recovered=length(early)-length(early_missing),
                     companion_points=length(lost)-length(missing), any_loss=int(bool(lost)),
                     any_recovery=int(missing != lost))
    ensure(not subtract(early, lost) and totals["before_points"] + totals["added_points"] ==
           totals["final_points"] + totals["lost_points"], "unbalanced_source_ranges")
    # The same passage can occur in several overlapping windows. These counts
    # deliberately have a different denominator from the point totals above.
    for uid in before:
        if uid in final:
            continue
        stage = "early" if uid not in pool else "late"
        original = intervals([refs[uid]])
        gaps = subtract(original, end)
        if not gaps:
            state = "one" if any(not subtract(original, single) for single in target) else "several"
        else:
            state = "absent" if gaps == original else "partial"
            if not subtract(gaps, hints):
                totals[stage + "_covered_with_companion"] += 1
        totals[stage + "_windows"] += 1
        totals[stage + "_" + state] += 1
    ensure(totals["skipped"] == totals["early_windows"] + totals["returned"]
           and 0 <= totals["early_recovered"] <= totals["companion_points"] <= totals["lost_points"],
           "unbalanced_exits")
    return totals

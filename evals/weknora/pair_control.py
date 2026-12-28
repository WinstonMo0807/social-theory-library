"""Post-unsealing specificity check. Never supply these labels to a retriever.

Compare matching versus all off-diagonal question/locator pairs in one
stratum. These other passages are NOT certified irrelevant. They may answer
the same question. Broad candidate lists can cover many even by chance.
"""
from statistics import median


def compare_locations(targets, windows, corpus_size):
    if not (type(corpus_size) is int and corpus_size > 0 and len(targets) > 1
            and targets.keys() == windows.keys()):
        raise ValueError("require the same complete stratum")
    assigned = set()
    for refs in targets.values():
        if not refs or assigned.intersection(refs) or len(refs) != len(set(refs)):
            raise ValueError("require separate locations per question")
        assigned.update(refs)
    universe = assigned.copy()
    own = other = 0
    sizes = []
    for key, refs in windows.items():
        current = set(refs)
        if len(current) != len(refs):
            raise ValueError("deduplicate each candidate set first")
        universe.update(current)
        sizes.append(len(current))
        for topic, anchors in targets.items():
            if current.intersection(anchors):
                if key == topic:
                    own += 1
                else:
                    other += 1
    if len(universe) > corpus_size:
        raise ValueError("inconsistent corpus size")
    n = len(targets)
    return dict(n=n, assigned=own, off_diagonal=other, comparisons=n*(n-1),
                median_size=median(sizes), min_size=min(sizes), max_size=max(sizes),
                mean_fraction=round(sum(sizes)/(n*corpus_size), 5),
                excess_percentage_points=round(100*(own/n - other/(n*(n-1))), 2))

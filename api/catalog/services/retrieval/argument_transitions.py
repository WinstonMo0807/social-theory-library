"""Read explicit argumentative transitions in their physical context.

The marker selects a place to look. It never labels a relation or supplies a
speaker. Neither side may cross a gap, a heading or another revision.
"""
import re
from collections import Counter
from difflib import SequenceMatcher
from unicodedata import normalize

from ..academic_reading import digest, ensure
from . import reading_queue as rq
from .section_recall import terms
from .wiki_match import FILLER

VERSION = "transitions-1"
MARK = {
    "example": r"例如|比如说|舉例來說|举例来说|比方说|for instance\b|for example\b",
    "reason": r"这是因为|這是因為|原因在于|原因在於|其原因是|之所以如此|理由是|this is because\b",
    "result": r"由此可见|由此可見|这就说明|可见，|因此|所以|因而|由此看来|therefore\b|consequently\b",
    "contrast": r"然而|但是|不过|相反|与此相反|與此相反|尽管如此|但这|可是|however\b|by contrast\b",
}
PREFIX = [(name, re.compile(r"^\s*(?:" + expr + ")", re.I)) for name, expr in MARK.items()]
GUARDS = {"quoted_before", "quote_continues", "nested", "unmatched_close", "open_right"}


def marker(text):
    for name, pattern in PREFIX:
        m = pattern.match(text)
        if m:
            return name
    return None


def body(book, row):
    return "".join(book.verify(row.proof))


def features(book, left, right):
    a, b = (normalize("NFKC", body(book, r)).casefold() for r in (left, right))
    shared = (terms(a).keys() & terms(b).keys()) - FILLER
    # Diagnostic only. A long phrase may contain many overlapping bigrams.
    block = SequenceMatcher(None, a, b, autojunk=False).find_longest_match()
    contained = set(terms(a[block.a:block.a+block.size]))
    return dict(shared=len(shared), one_phrase=bool(shared and shared <= contained),
                common_chars=block.size, repeated=a.strip()==b.strip(),
                flagged=bool(GUARDS.intersection(set(left.flags) | set(right.flags))),
                transition=bool(marker(b)), near=bool(set(left.windows) & set(right.windows)),
                spans_pages=any(len(r.proof["segments"])>1 for r in (left,right)),
                distance=abs(right.proof["segments"][0]["page_number"] -
                             left.proof["segments"][-1]["page_number"]))


def pairs(rows, book, check):
    """Yield every explicit opening and its immediate left context, including short fragments."""
    for j in range(1, len(rows)):
        if j % 128 == 1:
            check()
        a, b = rows[j-1:j+1]
        if a.stream != b.stream:
            continue
        typ = marker(body(book, b))
        if not typ:
            continue
        yield dict(id=digest([VERSION,book.snapshot,a.proof["id"],b.proof["id"]]),
                   index=j, kind=typ, signals=sorted(set(a.signals) | set(b.signals)),
                   flags=sorted(set(a.flags) | set(b.flags)),
                   shared_window=bool(set(a.windows) & set(b.windows)))


def qualify(book, a, b):
    """The trial balances input size and separates broken quotes. All leads remain discoverable."""
    texts = [body(book,r).strip() for r in (a,b)]
    return all(18 <= len(t) <= 145 and len(re.findall(r"[A-Za-z\u3400-\u9fff]",t))>=12
               and t.endswith(("。","！","？",".","?","!")) for t in texts) and not any(
                   GUARDS.intersection(row.flags) for row in (a,b))


def locate(book, plan, atlas, queue, check):
    rq.anchors(book, plan, atlas)
    ensure(queue["atlas"] == digest(atlas) and queue["snapshot"]==book.snapshot and
           queue["version"]==rq.VERSION, "changed_route")
    for index, (run, job) in enumerate(zip(atlas["runs"],queue["runs"],strict=True)):
        check()
        rows = list(rq.cr.lines(book,plan,run,check))
        ensure(digest([vars(x) for x in rows]) == job["route"], "different_text")
        yield index, rows


def inventory(book, plan, atlas, queue, check):
    """Keep no original text. Pick separate documents per family during sampling."""
    counts, best = Counter(), {}
    for index, rows in locate(book,plan,atlas,queue,check):
        for p in pairs(rows,book,check):
            j = p["index"]
            left, right = rows[j-1:j+1]
            kind = p["kind"]
            counts.update(leads=1, adjacent_same=int(p["shared_window"]),
                          crossed=int(any(len(r.proof["segments"])>1 for r in (left,right))),
                          quotation=int(bool(GUARDS.intersection(p["flags"]))))
            counts[kind] += 1
            if right.proof["segments"][0]["page_number"] >= 10 and qualify(book, left, right):
                counts["screened"] += 1
                candidate = dict(id=p["id"], run=index, pos=j, kind=kind)
                if kind not in best or candidate["id"] < best[kind]["id"]:
                    best[kind] = candidate
    return dict(snapshot=book.snapshot, counts=dict(counts), best=best)


def pick(inventories, omit, repeats):
    """Round robin strata. One control pair and one adjacent pair per newly sampled edition."""
    taken = set(omit)
    output = []
    for _ in range(repeats):
        for kind in ("reason", "example", "contrast", "result"):
            choices = [(row["best"][kind]["id"], ed) for ed, row in inventories.items()
                       if ed not in taken and kind in row["best"]]
            ensure(choices, "missing_stratum")
            _, ed = min(choices)
            output.append((ed, inventories[ed]["best"][kind]))
            taken.add(ed)
    return output


def select(book, plan, atlas, queue, choice, check):
    """Replace the left sentence with a non-adjacent, similarly long earlier sentence.

    Prefer similar shared-probe counts with the fixed right end.
    A displaced pair is a perturbation, not a labelled negative.
    """
    candidate, pos = None, choice["pos"]
    left = right = None
    for index, rows in locate(book,plan,atlas,queue,check):
        if index == choice["run"]:
            pair, = [p for p in pairs(rows,book,check) if p["index"] == pos]
            ensure(pair["id"]==choice["id"] and pair["kind"]==choice["kind"], "different_pair")
            left, right = rows[pos-1:pos+1]
            break
    ensure(left and right and qualify(book,left,right), "missing_source")
    size = len(body(book, left).strip())
    text = body(book, right)
    wanted = set(terms(text)) - FILLER
    weight = len(wanted & terms(body(book,left)).keys())
    # Retain original sentence order. Cross-run cases are allowed only as diagnostic controls.
    for index, rows in locate(book,plan,atlas,queue,check):
        if index > choice["run"]:
            break
        for i, row in enumerate(rows):
            if i % 128 == 0:
                check()
            if index == choice["run"] and i >= pos-3:
                break
            page = row.proof["segments"][-1]["page_number"]
            if right.proof["segments"][0]["page_number"] - page < 2:
                continue
            raw = body(book, row).strip()
            length = abs(len(raw)-size)
            if length > max(12, size//3) or raw == body(book,left).strip() or not qualify(book,row,right):
                continue
            score = len(wanted & terms(raw).keys())
            order = (abs(score-weight), length, row.proof["id"])
            if candidate is None or order < candidate[0]:
                candidate = (order, row)
    return left, right, candidate[1] if candidate else None

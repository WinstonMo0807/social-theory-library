"""Why did a selected quotation fail to open a second page?

Read every page, including those absent from the sparse signal guide. A repeated
string is a place to look, never a term, an attribution or a relationship.
"""
from collections import Counter
from itertools import groupby

from ..academic_reading import ensure
from . import book_wording as bw

echoes, rt = bw.echoes, bw.rt
STAGES = ("no_form", "no_other_page", "disputed", "listed_or_split",
          "no_row_signal", "other_clause_or_overlap", "local_signal")


def _matches(review, requested, check, counts, stages):
    """Stream in page order. In particular, do not require a page to have a guide row."""
    check()
    source = echoes.Edition(review.source)
    book = source.book
    requested = set(requested)
    source.uses = [(uid, p) for uid, p in source.uses if uid in requested
                   and uid in review.input_pages and p["role"] == "supports"]
    ensure(requested <= source.view.entries.keys() and {u for u, _ in source.uses} == requested,
           "unavailable_quote")
    words = echoes.compile_origins(source, check)
    stages.update(dict.fromkeys(requested, 0))
    for rows in words.values():
        for origin in rows:
            stages[origin.uid] = 1
    known = {rt.spelling_key(e["term"]) for e in source.index.entries.values()}
    marked, positions = {}, {}
    for n, pid, checksum, rows in source.guide["pages"]:
        check()
        page = book.pages[n-1]
        ensure((page.key, page.checksum) == (pid, checksum), "changed_page")
        marked[n] = {(a, b) for a, b, cues, _ in rows if cues}
        positions[n] = [(lo, hi) for row in rows for _, lo, hi in row[3]]

    def listed(ref):
        return any(lo <= s["start"] and s["end"] <= hi for s in ref["segments"]
                   for lo, hi in positions.get(s["page_number"], ()))

    for page in book.pages:
        check()
        n = page.number
        counts["pages"] += 1
        for sentence in rt.ctx.sentence_rows([(n, page.text)], max_chars=340):
            counts["sentences"] += 1
            if counts["sentences"] % 128 == 0:
                check()
            start, end = sentence.start, sentence.end
            held = any(start < b and a < end for a, b in review.excluded.get(n, ()))
            for lo, hi in bw.intervals(sentence.text):
                for _, origin, b, phrase in echoes.probes(sentence.text[lo:hi], words, ()):
                    check()
                    uid = origin.uid
                    if n in review.input_pages[uid]:
                        continue
                    stages[uid] = max(stages[uid], 2)
                    if held:
                        continue
                    stages[uid] = max(stages[uid], 3)
                    if rt.spelling_key(phrase) in known:
                        continue
                    basis, z, a = origin.part["ref"], origin.offset, start+lo+b
                    left = echoes.look.narrow(book, basis, z, z+len(phrase))
                    if not rt.consecutive(left, book) or listed(left):
                        continue
                    right = book.evidence([(n, a, a+len(phrase))])
                    if listed(right):
                        continue
                    line = book.evidence([(n, start, end)])
                    ensure(source.text(left) == source.text(right) == phrase
                           and rt.contains(basis, left) and rt.contains(line, right), "wrong_overlap")
                    row_signal = (start, end) in marked.get(n, ())
                    ensure(row_signal == bool(rt.ctx.signals(sentence.text, start)), "stale_signal")
                    nearby = echoes.argument_roles.nearby(book, line, right) if row_signal else {}
                    cues = {role:nearby[role] for role in rt.PRIORITY if role in nearby}
                    stage = 6 if cues else 5 if row_signal else 4
                    stages[uid] = max(stages[uid], stage)
                    counts[STAGES[stage]] += 1
                    yield source, origin, left, right, line, cues, stage

    ensure(all(counts[k] == source.guide["counts"].get(k, 0) for k in ("pages", "sentences")),
           "incomplete_scan")


def inventory(review, requested, check):
    """Same per-clause probes as book_wording. Keep one example per draft and the signal keys."""
    counts, examples, signals, stages = Counter(), {}, [], {}
    for source, origin, left, right, line, cues, stage in _matches(review, requested, check, counts, stages):
        uid = origin.uid
        length = sum(s["end"]-s["start"] for s in right["segments"])
        if cues:
            signals.append([uid, line["id"], length])
        if uid not in examples or length > examples[uid]["length"]:
            examples[uid] = dict(basis=origin.part["ref"]["id"], left=left["id"], right=right["id"],
                                 line=line["id"], length=length, stage=STAGES[stage])
    return dict(reasons={u: STAGES[stages[u]] for u in sorted(stages)}, counts=dict(counts),
                examples=examples, signals=sorted(signals))


def cards(review, query, check, *, skip=0, take=None, withdrawn=()):
    """Explicit exact-spelling browse. No changes to glossary recall or the default review workload."""
    ensure(skip >= 0 and (take is None or take > 0), "invalid_revisit_page")
    requested = {uid for uid, p in review.source.uses if uid in review.input_pages and p["role"] == "supports"}
    if not requested:
        return
    stream = _matches(review, requested, check, Counter(), {})
    for target, hits in groupby(stream, key=lambda row: row[4]["id"]):
        origins, seen = {}, set()
        for source, origin, left, right, line, cues, stage in hits:
            part = origin.part
            if query and query not in source.text(part["ref"]) and query not in source.text(line):
                continue
            if skip and not withdrawn:
                # No need to build a graph to skip a previously returned printed row.
                skip -= 1
                break
            for _, node, *_ in bw._bind(review, source, origin, left, right, line, cues, withdrawn):
                ensure(node["id"] not in seen, "duplicate_wording")
                seen.add(node["id"])
                entry = source.view.entries[origin.uid]
                unit = entry["unit"]
                parent = origins.setdefault(origin.uid, dict(id=origin.uid, question=unit["question"],
                           statement=unit["statement"], scope=unit["scope"].strip() or "未写明", paths=[]))
                evidence = [(part["ref"], "出发稿 · 直接依据"), (part["parent"], "依据所在原句"),
                            (left, "出发原话"), (right, "另一处原话")]
                evidence.extend((r, rt.SIGNALS[k]+"措辞") for k,r in cues.items())
                evidence.extend((p["ref"], "同稿其他选段 · "+rt.ROLES[p["role"]])
                                for p in entry["selected"] if p["ref"] != part["ref"])
                signal = ("同分句有"+"、".join(rt.SIGNALS[k] for k in cues)+"措辞" if cues else
                          "句内提示与重合处相交或隔着标点" if stage == 5 else "句内未检出独立提示")
                pages = "、".join(str(s["page_number"]) for s in left["segments"])
                n = right["segments"][0]["page_number"]
                label = f'第 {pages} 页与第 {n} 页都有「{source.text(left)}」 · {signal}'
                parent["paths"].append(dict(id=node["id"], label=label, evidence=evidence))
        if not origins:
            continue
        if skip:
            skip -= 1
            continue
        yield dict(id=target, kind=f"书内跨页追读 · 异页原话 · {len(origins)} 份待核稿",
                   text="两处有相同字串。请分别核对语义、发言者和适用条件。", origins=list(origins.values()),
                   evidence=[(line,"同版另一页 · 待核原文")])
        if take is not None:
            take -= 1
            if not take:
                return

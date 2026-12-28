"""Optional within-volume review of an unlisted spelling. Never extend the trusted lexicon."""
from ..academic_reading import digest, ensure
from . import reading_echoes as echoes, reading_terms as rt

VERSION = "book-wording-1"


def intervals(text):
    left = 0
    for m in echoes.argument_roles.BREAK.finditer(text):
        if left < m.start():
            yield left, m.start()
        left = m.end()
    if left < len(text):
        yield left, len(text)


def paths(review, requested, check, *, withdrawn=()):
    """One streaming pass, scoped to an already authorized Revisit. Do not replace its normal results."""
    source = echoes.Edition(review.source)
    requested = set(requested)
    ensure(requested <= source.view.entries.keys(), "unauthorized_draft")
    source.uses = [(uid, p) for uid, p in source.uses if uid in requested
                   and uid in review.input_pages and p["role"] == "supports"]
    words = echoes.compile_origins(source, check)
    if not words:
        return
    book = source.book
    known = {rt.spelling_key(e["term"]) for e in source.index.entries.values()}
    def listed(ref):
        for s in ref["segments"]:
            if any(lo <= s["start"] and s["end"] <= hi for lo,hi in positions.get(s["page_number"], ())):
                return True
        return False
    positions = {}
    for n, _, _, rows in source.guide["pages"]:
        check()
        positions[n] = [(lo,hi) for row in rows for _,lo,hi in row[3]]
    for n, pid, checksum, rows in source.guide["pages"]:
        check()
        page = book.pages[n-1]
        ensure(page.key == pid and page.checksum == checksum, "changed_page")
        for row in rows:
            start, end, marks, _ = row
            if not marks or any(start < b and a < end for a, b in review.excluded.get(n, ())):
                continue
            check()
            text = page.text[start:end]
            # Work per clause so an unrelated longer phrase elsewhere cannot win the row.
            for lo, hi in intervals(text):
                # Select the longest hit before rejecting known terms. Filtering first could
                # bring a suffix of a registered term back as an apparently novel phrase.
                for _, origin, b, phrase in echoes.probes(text[lo:hi], words, ()):
                    if n in review.input_pages[origin.uid] or rt.spelling_key(phrase) in known:
                        continue
                    check()
                    rt.ctx.verify_row(page.text, row, source.index.entries)
                    a, z = start+lo+b, origin.offset
                    basis = origin.part["ref"]
                    left = echoes.look.narrow(book, basis, z, z+len(phrase))
                    if not rt.consecutive(left, book):
                        continue
                    right = book.evidence([(n, a, a+len(phrase))])
                    if listed(left) or listed(right):
                        continue
                    line = book.evidence([(n, start, end)])
                    nearby = echoes.argument_roles.nearby(book, line, right)
                    cues = {r:nearby[r] for r in rt.PRIORITY if r in nearby}
                    if not cues:
                        continue
                    ensure(source.text(left) == source.text(right) == phrase and rt.contains(basis, left)
                           and rt.contains(line, right), "wrong_overlap")
                    yield from _bind(review, source, origin, left, right, line, cues, withdrawn)


def _bind(review, source, origin, left, right, line, cues, withdrawn):
    """Bind either route only after both exact ranges have been checked against the current edition."""
    book = source.book
    position, = line["segments"]
    start, end, n = position["start"], position["end"], position["page_number"]
    pid = position["page_id"]
    basis = origin.part["ref"]
    phrase = source.text(left)
    seed = rt.Seed(origin.uid, origin.part, left)
    parent = rt.reading_node(source, seed)
    refs = [basis["id"], left["id"], right["id"], line["id"], source.index.fingerprint,
            *(r["id"] for r in cues.values()), pid]
    refs.extend(s["page_id"] for ref in source.parents[seed.unit]["context"]
                for s in ref["segments"])
    for i, j, ref in review.sentences.get(n, ()):
        if start < j and i < end:
            book.verify(ref)
            refs.append(ref["id"])
    node = dict(kind="book_wording", protocol=VERSION, state="machine_candidate",
                parents=[parent["id"]], refs=list(dict.fromkeys(refs)),
                subject=seed.unit, target=line["id"], positions=[left["id"], right["id"]],
                signals=list(cues), length=len(phrase), approval="unreviewed",
                meaning="unverified", speaker_verified=False,
                publication_eligible=False, retrieval_eligible=False)
    node = dict(node, id=digest(node))
    graph = rt.ResearchLinks([parent, node], set(parent["refs"]) | set(node["refs"]),
                             withdrawn=withdrawn)
    if node["id"] in graph.nodes:
        yield graph, node, left, right, line, cues

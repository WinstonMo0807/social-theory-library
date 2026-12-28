"""Navigate a later clause back to both ends of a quotation, within one revision.

A pair establishes punctuation only. Never infer a speaker from proximity, or
turn an outside comment into part of the words being quoted.
"""
from bisect import bisect_right
from collections import Counter

from ..academic_reading import digest, ensure
from ..academic_links import ResearchLinks
from . import attribution_scope as speech, reported_passages as reports

VERSION = "quote-continuation-1"
BLOCK = {"nested", "straight", "other_frame", "embedded", "several", "hypothetical",
         "denied", "inside_quote", "unclear_recipient", "unclear_end", "damaged"}


def edge(ref, right=False):
    segment = ref["segments"][-1 if right else 0]
    return (segment["page_number"], segment["end" if right else "start"])


def span(book, left, right):
    n, a = left
    m, b = right
    ensure(1 <= n <= m <= len(book.pages) and m-n < 100 and
           0 <= a < len(book.pages[n-1].text) and 0 < b <= len(book.pages[m-1].text), "bounds")
    coords = []
    for i in range(n, m+1):
        page = book.pages[i-1]
        ensure(page.text.strip(), "blank_page")
        coords.append((i, a if i == n else 0, b if i == m else len(page.text)))
    return book.evidence(coords)


def intervals(book, plan, run, lines, check, counts):
    """Reuse the audited route. Save only coordinates and the evidence identity."""
    audit = reports.marks.audit(book, plan, run, check)
    states = reports.line_scopes(lines, audit)
    starts = [edge(line.proof) for line in lines]
    ends = [edge(line.proof, True) for line in lines]
    for i, mark in enumerate(sorted(audit["records"], key=lambda m: m["open"] or m["close"])):
        if not i % 64:
            check()
        if not reports.paired(mark):
            continue
        counts["pairs"] += 1
        start = tuple(mark["open"][:2])
        n, pos, _ = mark["close"]
        stop = (n, pos+1)
        a = bisect_right(starts, start)-1
        b = bisect_right(starts, (n, pos))-1
        if a == b:
            continue
        counts["across"] += 1
        if reports.UNCERTAIN.intersection(mark["flags"]):
            counts["uncertain"] += 1
            continue
        ensure(0 <= a < b and lines[a].stream == lines[b].stream, "gap")
        before = a - int(starts[a] == start and a and lines[a-1].stream == lines[a].stream)
        after = b + int(ends[b] == stop and b+1 < len(lines) and lines[b+1].stream == lines[b].stream)
        if ends[after][0] - starts[before][0] >= 100:
            counts["long"] += 1
            continue
        ref = span(book, start, stop)
        flags = set(mark["flags"])
        if {"ambiguous","unmatched_open","unmatched_close","entered"}.intersection(states[a]):
            flags.add("damaged")
        # Keep even quotes ending in punctuation alone separately accounted for.
        rest = span(book, starts[a+1], stop)
        if not any(c.isalpha() for text in book.verify(rest) for c in text):
            counts["punctuation"] += 1
            continue
        yield dict(first=list(starts[before]), last=list(ends[after]), start=list(start),
                   stop=list(stop), second=list(starts[a+1]), flags=sorted(flags),
                   passage=ref["id"], lines=b-a+1,
                   boundary=not bool(set(lines[a].windows) & set(lines[b].windows)))


def value(book, proof):
    return "".join(book.verify(proof))


def exclusive_end(book, point):
    # At column zero the exclusive endpoint belongs to the preceding page.
    n, offset = point
    if offset:
        return n, offset
    ensure(n > 1, "no_preceding_page")
    return n-1, len(book.pages[n-2].text)


def read(book, row, forms):
    """The opening verb and the closing comment never share a searchable field."""
    start, stop = tuple(row["start"]), tuple(row["stop"])
    first, last = tuple(row["first"]), tuple(row["last"])
    ensure(first <= start < tuple(row["second"]) < stop <= last, "disordered")
    ref = span(book, start, stop)
    literal = value(book, ref)
    ensure(ref["id"] == row["passage"] and reports.marks.QUOTE.get(literal[0]) == literal[-1]
           and len(literal) > 2, "quote_changed")
    fields = dict(passage=ref)
    if first < start:
        fields["before"] = span(book, first, exclusive_end(book, start))
    if stop < last:
        begin = stop if stop[1] < len(book.pages[stop[0]-1].text) else (stop[0]+1, 0)
        fields["after"] = span(book, begin, last)
    lead = value(book, fields["before"]) if "before" in fields else ""
    tail = value(book, fields["after"]) if "after" in fields else ""
    flags = set(row["flags"])
    if reports.AFTER.match(tail):
        flags.add("other_frame")
    kind = "missing"
    if lead:
        # A name or a reporting verb elsewhere in the paragraph is insufficient.
        first_part = value(book, span(book, start, exclusive_end(book, row["second"])))
        frames = speech.turns(lead + first_part, forms)
        anchored = [t for t in frames if t["spans"]["words"][0] == len(lead)]
        if len(anchored) == 1:
            turn, = anchored
            flags.update(set(turn["issues"])-{"open_quote"})
            if len(frames) > 1:
                flags.add("several")
            kind = turn["kind"]
            for k in ("actor","recipient","verb","denial","title","honorific"):
                if k in turn["spans"]:
                    fields[k] = speech.notes.narrow(book,fields["before"],*turn["spans"][k])
    for role, x, y in reports.cues.signals(literal[1:-1], 1):
        name = reports.cues.ROLES[role]
        if name in reports.CONDITION and name not in fields and x < y:
            fields[name] = speech.notes.narrow(book,ref,x,y)
    allowed = (kind in speech.NAME | {"role"} and "actor" in fields and not BLOCK.intersection(flags))
    entry = dict(kind="quotation_context", version=VERSION, state="machine_candidate",
                 edition=book.source["edition"], parents=[], refs=list(dict.fromkeys(r["id"] for r in fields.values())),
                 parts={k:r["id"] for k,r in fields.items()}, flags=sorted(flags), actor_kind=kind,
                 actor_searchable=bool(allowed), speaker_verified=False, retrieval_eligible=False,
                 publication_eligible=False, approval="unreviewed")
    return dict(entry, id=digest(entry)), fields


def build(book, plan, atlas, queue, forms, check):
    rows, counts = [], Counter()
    for idx, lines in speech.transitions.locate(book,plan,atlas,queue,check):
        counts["sentences"] += len(lines)
        run = atlas["runs"][idx]
        for row in intervals(book,plan,run,lines,check,counts):
            check()
            node, fields = read(book,row,forms)
            counts.update(saved=1, cross=int(len(fields["passage"]["segments"])>1),
                          windows=int(row["boundary"]), actor=int(node["actor_searchable"]),
                          lead=int("verb" in fields), tail=int("after" in fields),
                          condition=int("condition" in fields), nested=int("nested" in node["flags"]))
            rows.append(dict(row,run=idx,uid=node["id"]))
    ensure(counts["across"] == sum(counts[k] for k in ("uncertain","punctuation","long","saved"))
           and len({x["passage"] for x in rows}) == len(rows), "pair_coverage")
    return dict(snapshot=book.snapshot, atlas=digest(atlas), version=VERSION,
                lexicon=forms.lexicon, counts=dict(counts), rows=rows)


def selected(book, atlas, table, forms, check, *, actor="", query="", clip=None):
    ensure(table["version"] == VERSION and table["snapshot"] == book.snapshot == atlas["snapshot"]
           and table["lexicon"] == forms.lexicon and atlas["edition"] == book.source["edition"]
           and table["atlas"] == digest(atlas), "scope_changed")
    if clip is not None:
        book.verify(clip)
        ensure(span(book,edge(clip),edge(clip,True)) == clip, "non_continuous_clip")
    for row in table["rows"]:
        check()
        if clip is not None and not (tuple(row["start"]) < edge(clip) and
                                     edge(clip,True) < tuple(row["stop"])):
            continue
        ensure(0 <= row["run"] < len(atlas["runs"]), "wrong_run")
        run = atlas["runs"][row["run"]]
        ensure(run["start"] <= row["first"] and
               row["last"] <= run["end"], "wrong_section")
        node, fields = read(book,row,forms)
        ensure(node["id"] == row["uid"], "context_changed")
        if actor and (not node["actor_searchable"] or value(book,fields["actor"]) != actor):
            continue
        if query and query not in value(book,fields["passage"])[1:-1]:
            continue
        yield node,fields


def graph(book, items, withdrawn=()):
    """Ephemeral private Wiki backlinks. Losing an outside context hides its review block."""
    nodes, valid, off = [], set(), set(withdrawn)
    if any(book.source.get(k) in off for k in ("scope","work","asset","edition","rev","revision")):
        return ResearchLinks([], [])
    for node, fields in items:
        ensure(node["id"] == digest({k:v for k,v in node.items() if k!="id"}) and
               node["parts"] == {k:v["id"] for k,v in fields.items()} and
               node["refs"] == list(dict.fromkeys(node["parts"].values())) and
               not any(node[k] for k in ("speaker_verified","retrieval_eligible","publication_eligible")),
               "unbound")
        for ref in fields.values():
            book.verify(ref)
            if not any(s["page_id"] in off for s in ref["segments"]):
                valid.add(ref["id"])
        nodes.append(node)
        nodes.append(dict(kind="wiki_block",id=digest([VERSION,"block",node["id"]]),
                          parents=[node["id"]], refs=[fields["passage"]["id"]], edition=node["edition"],
                          state="machine_draft",speaker_verified=False,retrieval_eligible=False,
                          publication_eligible=False,approval="unreviewed"))
    return ResearchLinks(nodes,valid,withdrawn=off)

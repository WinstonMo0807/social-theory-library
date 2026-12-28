"""Recover omitted quote intervals without replacing a signed excerpt or guessing its author."""
from collections import defaultdict

from ..academic_reading import digest, ensure
from ..academic_links import ResearchLinks
from . import report_backlinks as bridge

VERSION = "quotation-context-1"


def difference(outer, used):
    """Subtract half-open ranges per revision page, including interior gaps."""
    consumed = defaultdict(list)
    for page, a, b in bridge._segments(used):
        consumed[page].append((a, b))
    for seg in outer["segments"]:
        pos, stop = seg["start"], seg["end"]
        for a, b in consumed[seg["page_id"]]:
            if stop <= a or b <= pos:
                continue
            if a > pos:
                yield seg["page_number"], pos, a
            pos = max(pos,b)
        if pos < stop:
            yield seg["page_number"], pos, stop


def source(book, value):
    ref = book.evidence(value["spans"])
    ensure(ref["id"] == value["evidence"] and book.verify(ref) == value["segments"], "different_excerpt")
    return ref


def recover(book, record, edge, roles):
    """Keep the old draft, the proposed outer quote and each unrepresented part independently accessible."""
    ensure(edge["kind"]=="quotation_review" and edge["edition"]==book.source["edition"]
           and digest({k:v for k,v in edge.items() if k!="id"})==edge["id"], "wrong_edge")
    quote = record["passage"]
    block = digest([bridge.reports.VERSION,record["id"],"wiki"])
    ensure(block == edge["parents"][1] and quote["id"]==edge["refs"][0] and
           record["id"]==digest({k:v for k,v in record.items() if k!="id"}), "changed_record")
    context = source(book,roles["context"])
    focus = source(book,roles[edge["focus"]])
    ensure(context["id"] in edge["refs"] and
           (edge["position"]=="outside_focus" or focus["id"] in edge["refs"]), "wrong_context")
    parts = book.verify(quote)
    left, right = book.verify(record["opening"]), book.verify(record["closing"])
    first, last = quote["segments"][0], quote["segments"][-1]
    ensure(parts[0][0] == left[0] and parts[-1][-1] == right[0] and
           first["start"] == record["opening"]["segments"][0]["start"] and
           first["page_id"] == record["opening"]["segments"][0]["page_id"] and
           last["end"] == record["closing"]["segments"][0]["end"] and
           last["page_id"] == record["closing"]["segments"][0]["page_id"] and
           bridge.reports.marks.QUOTE.get(left[0]) == right[0], "missing_delimiter")
    spans = list(difference(quote,context))
    ensure(bool(spans) != edge["complete_context"], "inconsistent_coverage")
    flags = set(record["flags"])
    if left==['"'] and len(parts)>1:
        flags.add("check_straight_pair")
    missing = []
    front, back = context["segments"][0], context["segments"][-1]
    for n,a,b in spans:
        side = ("before" if (n,b)<=(front["page_number"],front["start"]) else
                "after" if (n,a)>=(back["page_number"],back["end"]) else "between")
        ref = book.evidence([(n,a,b)])
        missing.append(dict(side=side,ref=ref))
    extra = []
    for signal in record["signals"]:
        target = signal["trigger"]
        book.verify(target)
        if signal["kind"]=="following" or not list(difference(target,context)):
            continue
        ensure(not list(difference(target,quote)), "outside_signal")
        book.verify(signal["clause"])
        extra.append(signal)
    before = sum(len(text) for text in parts)
    omitted = sum(b-a for n,a,b in spans)
    ensure(0<=omitted<=before, "overlap")
    refs = [context,focus,quote,record["opening"],record["closing"]]
    refs += [p["ref"] for p in missing]
    refs += [s[k] for s in extra for k in ("trigger","clause")]
    info = dict(kind="context_supplement", state="machine_candidate", source=VERSION, parents=[edge["id"]],
                refs=list(dict.fromkeys(p["id"] for p in refs)), edition=edge["edition"], flags=sorted(flags),
                omitted=omitted, length=before, missing=missing, extra=extra, speaker_verified=False,
                publication_eligible=False, retrieval_eligible=False, voice="未明", approval="unreviewed")
    return dict(info,id=digest(info))


def supplement(book, graph, projection, reports, *, withdrawn=()):
    """Attach new dependencies to a live per-edition graph. Dropping one addition never edits its parent."""
    by_block = {digest([bridge.reports.VERSION,r["id"],"wiki"]):r for r in reports}
    nodes = list(graph.nodes.values())
    for edge in graph.collection(kind="quotation_review"):
        old, quoted = edge["parents"]
        draft = projection.draft(old)
        ensure(draft and draft["edition"] == book.source["edition"],"inactive_note")
        row = recover(book,by_block[quoted],edge,draft["sources"][draft["focus"]]["roles"])
        if row["missing"]:
            nodes.append(row)
    return ResearchLinks(nodes,{v for r in nodes for v in r["refs"]},withdrawn=withdrawn)

"""Reconstruct what a second reading could cite, saw only as context, or never saw.

Read-only. Call with freshly authorized volumes and replayed records. Never infer a
disagreement or a missing argument from proximity or the presence of a marker.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from ..retrieval import argument_transitions as transitions
from ..retrieval import chapter_lookups as look
from ..retrieval import ordered_compilation as oc
from ..retrieval import review_cues as cues

VERSION = digest(["reading-context-2", oc.VERSION, transitions.VERSION, cues.SELECTION_VERSION])
LABELS = dict(cues.LABELS, example="举例用语", reason="原因用语", result="推论用语", contrast="转折用语")


def offsets(text, head):
    body = text[head:]
    markers = set(cues.selection_offsets(body))
    for name, pattern in transitions.PREFIX:
        found = pattern.match(body)
        if found:
            markers.add((name, len(body) - len(body.lstrip()), found.end()))
            break
    return sorted((start + head, end + head, kind) for kind, start, end in markers)


def _input(book, rows, record):
    source = record["source"]
    a, b, model = record["start"], record["stop"], source["model"]
    ensure(0 <= a < b <= len(rows), "wrong_window")
    request = oc.request(book, rows, a, b, model)
    if "retry_of" in source:
        ensure(source["retry_of"] == request[0], "wrong_retry")
        request = oc.retry_request(book, rows, a, b, model)
    ensure(request[0] == source["input"] and record["context"] == oc.cr.context(book, rows, a, b)[1]
           and [c["id"] for c in record["coverage"]] == [r.proof["id"] for r in rows[a:b]], "wrong_context")
    parts = oc.clauses.sections(book, rows[a:b])[1]
    choices = {(parent["id"], piece["id"]) for _, piece, parent in parts.values()}
    for entry in record["entries"]:
        selected = entry["selected"]
        ensure([(s["role"], s["ref"]) for s in selected] ==
               [(s["role"], s["ref"]) for s in entry["unit"]["evidence"] if s["role"] != "context"]
               and all((s["parent"]["id"], s["ref"]["id"]) in choices for s in selected), "wrong_choice")
    return request[2]


def _window(rows, a, b):
    # Never jump over a gap, even if a following stream reuses the same number.
    left, right = a, b
    for _ in range(2):
        if left and rows[left-1].stream == rows[a].stream:
            left -= 1
        if right < len(rows) and rows[right].stream == rows[a].stream:
            right += 1
    return range(left, right)


def _ranges(text, distance, body):
    if distance == -1:
        ensure(text.endswith(body["前文"]), "wrong_suffix")
        return len(text) - len(body["前文"]), len(text)
    if distance == 1:
        ensure(text.startswith(body["后文"]), "wrong_prefix")
        return 0, len(body["后文"])
    return (0, 0) if distance else (0, len(text))


def inspect_record(book, rows, record, title=None, *, withdrawn=()):
    """One group per request. A sibling reading may already use the passage."""
    off = set(withdrawn)
    view = oc.project(book, [record], off)
    entries = record["entries"]
    if any(e["unit"]["id"] not in view.notes for e in entries):
        return None
    # No unit can carry the revocation when binding rejected all proposed evidence.
    if not entries and (record["id"] in off or
                        any(book.source.get(k) in off for k in ("work","edition","rev","revision","asset","scope")) or
                        any(record["source"].get(k) in off for k in (
                            "retry_of","input","response","initial","initial_response"))):
        return None
    a, b = record["start"], record["stop"]
    body = _input(book, rows, record)
    if title and (title["id"] in off or any(s["page_id"] in off for s in title["segments"])):
        return None
    assignments = defaultdict(set)
    for e in entries:
        for part in e["selected"]:
            assignments[part["parent"]["id"]].add(e["unit"]["id"])
    units = [e["unit"]["id"] for e in entries]
    lines = []
    for i in _window(rows, a, b):
        ref = rows[i].proof
        if ref["id"] in off or any(s["page_id"] in off for s in ref["segments"]):
            return None
        text = "".join(book.verify(ref))
        distance = i-a if i < a else i-b+1 if i >= b else 0
        start, stop = _ranges(text, distance, body)
        if not distance:
            offered = "".join(piece for _, parent, piece in body["原文"] if int(parent) == i-a+1)
            ensure(text.rstrip() == offered.rstrip(), "missing_original")
        # Partial selection within the same sentence is already handled by #核引.
        unused = [u for u in units if u not in assignments[ref["id"]]] if not distance else []
        marks = []
        if distance or unused or not entries:
            head = look.body_start(book, ref, title)
            for lo, hi, kind in offsets(text, head):
                state = ("selectable" if not distance else "background" if start <= lo and hi <= stop
                         else "outside" if hi <= start or stop <= lo else "partial")
                marker = look.narrow(book, ref, lo, hi)
                if marker["id"] in off:
                    return None
                marks.append(dict(kind=kind, visibility=state, ref=marker))
        lines.append(dict(ref=ref, distance=distance, start=start, stop=stop, unused=unused, marks=marks))
    if entries and not any(line["marks"] for line in lines):
        return None
    # Keep an intervening sentence intact. Do not attach unrelated outer context.
    lines = [line for line in lines if abs(line["distance"]) < 2 or line["marks"]]
    data = dict(version=VERSION, record=record["id"], units=units, lines=lines, state="machine_candidate",
                speaker_verified=False, retrieval_eligible=False, publication_eligible=False)
    return dict(data, id=digest(data))


def windows(book, atlas, queue, records, view, check):
    """Reopen only the ordered runs containing these verified second readings."""
    plan = book.plan(check, 780)
    order = {p["input"]: i for i, run in enumerate(queue["runs"]) for p in run["packets"]}
    groups = defaultdict(list)
    for record in records:
        ensure(all(e["unit"]["id"] in view.notes and e["unit"]["id"] in view.graph.nodes
                   for e in record["entries"]), "withdrawn")
        groups[order[record["source"]["initial"]]].append(record)
    for i in sorted(groups):
        rows = oc.progress.rq.reopen(book, plan, atlas, queue, i, queue["model"], check)
        title = atlas["runs"][i].get("title")
        for record in groups[i]:
            check()
            yield record, rows, title

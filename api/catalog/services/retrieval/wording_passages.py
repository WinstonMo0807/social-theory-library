"""Revision-bound reading of naming and speaking positions, without assigning a sense or stance."""
from collections import Counter, defaultdict
import re

from ..academic_links import ResearchLinks
from ..academic_reading import STOP, digest, ensure
from . import scholarly_context as context, speech_evidence as speech, context_names

# A following first-person reaction is a separate location. The text does not
# establish who "I" is, or whether the two sentences constitute a dialogue.
REPLY = re.compile(r"[\s，,；;]*(?:但是|然而|可是|但|而)?[，, \t]*(?:我们|我|本文|本书)"
                   r"\s*(?:明确|完全|并不|并非|不)?(?:赞同|同意|反对|不赞成|批评|质疑|反驳)")
ROLES = {"condition", "objection", "negation", "revision", "method", "note"}
SIDE = 600


def bounds(book, n, a, b):
    """Map the bounded local text to page offsets. Never interpolate a missing page."""
    ensure(0 < n <= len(book.pages) and 0 <= a < b <= len(book.pages[n-1].text), "invalid_origin")
    page = book.pages[n-1].text
    pieces = []
    if n > 1 and a < SIDE:
        left = book.pages[n-2].text
        if left.strip():
            pieces.append((n-1, max(0, len(left)-(SIDE-a)), len(left)))
    pieces.append((n, max(0, a-SIDE), min(len(page), b+SIDE)))
    if n < len(book.pages) and b+SIDE > len(page):
        right = book.pages[n].text
        if right.strip():
            pieces.append((n+1, 0, min(len(right), b+SIDE-len(page))))
    text = ""
    parts = []
    for i, x, y in pieces:
        if i == n:
            offset = len(text)-x
        start = len(text)
        text += book.pages[i-1].text[x:y]
        parts.append((i, x, start, len(text)))

    def locate(x, y):
        ensure(0 <= x < y <= len(text), "outside_window")
        return [(i, u+max(x-l, 0), u+min(y, r)-l) for i, u, l, r in parts if x < r and l < y]

    first, last = a+offset, b+offset
    stops = list(STOP.finditer(text))
    left = max((m.end() for m in stops if m.end() <= first), default=0)
    end = next((m.end() for m in stops if m.end() >= last), None)
    flags = []
    if left == 0 and (pieces[0][0] != 1 or pieces[0][1]):
        flags.append("open_left")
    if end is None:
        flags.append("open_right")
        end = len(text)
    if len(locate(left, end)) > 1:
        flags.append("physical_join")
    return text, locate, offset, left, end, flags


def quotation_flags(text):
    stack = []
    flags = set()
    for char in text:
        if stack and stack[-1] == char:
            stack.pop()
        elif char in speech.QUOTE:
            if stack:
                flags.add("nested")
            stack.append(speech.QUOTE[char])
        elif char in speech.QUOTE.values():
            flags.add("unbalanced")
    if stack:
        flags.add("unbalanced")
    return flags


def check_speech(book, node):
    n = node["page"]
    a, b = node["range"]
    ref = book.evidence([(n, a, b)])
    source = book.verify(ref)[0]
    spans = node["spans"]
    ensure(node["kind"] == "speech_location" and node["state"] == "machine_candidate"
           and {"speaker", "reporting", "proposition"} <= spans.keys(), "unexpected_speech")
    for x, y, uid in spans.values():
        ensure(a <= x < y <= b and book.evidence([(n, x, y)])["id"] == uid, "wrong_speech")
    x, y, _ = spans["speaker"]
    people = [source[x-a:y-a]] if not node["hints"][0] or node["hints"][0] not in ("作者", "编者", "译者") else []
    # Some names have an explicit editorial role prefix.
    for names in (people, [source[x-a:y-a]]):
        if any(result["id"] == node["id"] and
               {k:v["id"] for k,v in result["evidence"].items()} == {k:v[2] for k,v in spans.items()}
               for result in speech.inspect(book, ref, names)):
            return
    raise ValueError("speech_frame_changed")


def reading(book, n, hit=None, voices=()):
    """A position is either a naming expression or one explicit speech frame."""
    flags = set()
    if hit:
        a, b, x, y, term, uid, tid = hit
        page = book.pages[n-1]
        ensure(hit[:5] in context_names.names(page.text) and
               book.evidence([(n, a, b)])["id"] == uid and
               book.evidence([(n, x, y)])["id"] == tid, "wrong_naming")
        linked = [v for v in voices if v["spans"]["proposition"][0] <= a and
                  b <= v["spans"]["proposition"][1]]
        if not linked:
            flags.add("unknown_voice")
    else:
        ensure(len(voices) == 1, "invalid_voice")
        linked = voices
        a, b = voices[0]["range"]
        uid = voices[0]["id"]
        term = None
    if len(linked) > 1:
        flags.add("multiple_frames")
    voice = linked[0] if len(linked) == 1 else None
    if voice:
        ensure(voice["page"] == n, "different_page")
        check_speech(book, voice)
        flags.update(voice["flags"])
        a, b = min(a, voice["range"][0]), max(b, voice["range"][1])
    text, locate, offset, left, end, edges = bounds(book, n, a, b)
    flags.update(edges)
    flags.update(quotation_flags(text[left:end]))
    roles = {}

    def mark(label, x, y):
        ref = book.evidence(locate(x, y))
        ensure("".join(book.verify(ref)) == text[x:y], "offset_mismatch")
        roles[label] = [ref["id"], [[s["page_number"], s["start"], s["end"]] for s in ref["segments"]]]

    def cues(zone, x, y):
        for kind, p, q in context.signals(text[x:y], x):
            name = context.ROLES[kind]
            if name in ROLES:
                mark(zone+"."+name, p, q)

    mark("context", left, end)
    if hit:
        mark("naming", offset+hit[0], offset+hit[1])
        mark("term", offset+hit[2], offset+hit[3])
    if voice:
        spans = voice["spans"]
        for label, (x, y, _) in spans.items():
            mark(label, offset+x, offset+y)
        p, q, _ = spans["proposition"]
        p, q = p+offset, q+offset
        cues("proposition", p, q)
        # Check a reply just following an explicitly delimited statement,
        # including a new sentence. A nearby negation is never transferred.
        response = REPLY.match(text, q)
        if not response and not text[q:end].strip("。！？”’」』.?! \t\n"):
            response = REPLY.match(text, end)
        if response and not ({"nested", "unbalanced", "multiple_frames"} & flags):
            x = response.start()
            while text[x].isspace():
                x += 1
            y = next((m.end() for m in STOP.finditer(text, response.end())), None)
            if y is None:
                y = len(text)
                flags.add("open_reply")
            mark("reply", x, y)
            cues("reply", x, y)
            if len(locate(x, y)) > 1 or locate(x, y)[0][0] != n:
                flags.add("physical_join")
        if q < end and "reply" not in roles and text[q:end].strip("。！？”’」』.?! \t\n"):
            flags.add("unassigned_tail")
    else:
        cues("context", left, end)
    refs = list(dict.fromkeys(v[0] for v in roles.values()))
    row = dict(kind="wording_location", edition=book.source["edition"], origin=uid, term=term,
               speech=voice["id"] if voice else None, roles=roles, refs=refs, parents=[],
               flags=sorted(flags), state="machine_candidate", publication_eligible=False,
               retrieval_eligible=False)
    return dict(row, id=digest(row))


def network(records, withdrawn=()):
    nodes = []
    proofs = set()
    excluded = set(withdrawn)
    by_speech = {r["origin"]:r["id"] for r in records if r["term"] is None}
    for row in records:
        ensure(row["id"] == digest({k:v for k,v in row.items() if k != "id"})
               and set(row["refs"]) == {v[0] for v in row["roles"].values()}, "corrupt_reading")
        if row["origin"] in excluded or (row["speech"] and row["speech"] in excluded):
            excluded.add(row["id"])
        proofs.update(row["refs"])
        if row["term"] and row["speech"]:
            ensure(row["speech"] in by_speech, "missing_speech")
            row = dict(row, parents=[by_speech[row["speech"]]])
        block = dict(kind="wiki_block", state="machine_draft", edition=row["edition"], term=row["term"],
                     parents=[row["id"]], refs=[row["roles"]["context"][0]], review_required=True)
        nodes.extend((row, dict(block, id=digest(block))))
    return ResearchLinks(nodes, proofs, withdrawn=excluded)


def compile_book(book, naming, speech_data, check):
    src = book.source
    ensure(naming["source"] == src and naming["state"] == "unreviewed_wording"
           and speech_data["edition"] == src["edition"] and speech_data["revision"] == src["revision"]
           and speech_data["approved"] is False, "unmatched_inputs")
    by_page = defaultdict(list)
    rows = []
    counts = Counter()
    for node in speech_data["nodes"]:
        if node["kind"] == "speech_location":
            check()
            n = node["page"]
            by_page[n].append(node)
            rows.append(reading(book, n, voices=[node]))
            counts["speech"] += 1
    for n, uid, checksum, hits in naming["pages"]:
        check()
        page = book.pages[n-1]
        ensure((page.key, page.checksum) == (uid, checksum), "stale_page")
        for hit in hits:
            row = reading(book, n, hit, by_page[n])
            rows.append(row)
            counts["linked"] += int(bool(row["speech"]))
    graph = network(rows)
    ensure(len(graph.nodes) == len(rows)*2 and len({v["origin"] for v in rows}) == len(rows), "lost_rows")
    for row in rows:
        counts.update(row["flags"])
        counts.update(row["roles"].keys())
    return dict(source=src, rows=rows, counts=dict(counts), state="unreviewed", model_calls=0)

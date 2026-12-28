"""Physical reading intervals and literal chapter pointers, independent of model output."""
from collections import Counter, defaultdict
from itertools import groupby
import re

from ..academic_reading import digest, ensure

VERSION = "chapter-map-1"
CHAPTER = re.compile(r"第[零〇一二三四五六七八九十百两壹贰叁肆伍陆柒捌玖拾0-9０-９]{1,8}章")


def tight(text):
    return "".join(text.split())


def heading_ref(book, heading):
    """Only white space may differ. Never move the start to a later mention."""
    n, start = heading["page"], heading["start"]
    text = book.pages[n-1].text
    title = tight(heading["title"])
    if not title:
        return None
    seen = 0
    for j in range(start, len(text)):
        if text[j].isspace():
            continue
        if text[j] != title[seen]:
            return None
        seen += 1
        if seen == len(title):
            return book.evidence([(n, start, j+1)])
    return None


def intervals(book, plan, assignment, check):
    """Partition direct heading runs. A run does not include its subordinate sections."""
    ensure(plan["snapshot"] == assignment["snapshot"] == book.snapshot and
           book.headings == plan["headings"] and plan["source"] == book.source, "wrong_edition")
    heads = {h["id"]: h for h in book.headings}
    counts = Counter((h["page"], h["start"]) for h in book.headings)
    ensure(len(heads) == len(book.headings) and None not in heads, "duplicate_heading")
    parts = plan["parts"]
    slots = assignment["assignments"]
    ensure(len(parts) == len(slots), "missing_assignment")
    runs, used = [], set()
    for group, rows in groupby(enumerate(parts), lambda x: x[1]["group"]):
        check()
        ensure(group not in used and (group is None or group in heads), "heading_order")
        used.add(group)
        rows = list(rows)
        first, last = rows[0][0], rows[-1][0]
        start = parts[first]["ranges"][0][:2]
        end = parts[last]["ranges"][-1]
        flags = []
        h = heads.get(group)
        title = None
        if not h:
            flags.append("unassigned")
        else:
            ensure(start == [h["page"], h["start"]], "wrong_heading")
            if counts[tuple(start)] != 1:
                flags.append("shared_start")
            title = heading_ref(book, h)
            if not title:
                flags.append("title_unmatched")
            if h["kind"] in ("observed", "provisional"):
                flags.append("inferred")
        if book.source.get("structure_status") != "mapped":
            flags.append("structure_review")
        for i, part in rows:
            if not i % 64:
                check()
            ensure(part["proof"] == slots[i][0] and type(slots[i][2]) is int and
                   slots[i][2] >= 0, "changed_slots")
        # Track any trailing empty pages before the next text, including at the end of a book.
        stop = (parts[last+1]["ranges"][0][0] if last+1 < len(parts) else len(book.pages)+1)
        gaps = [n for n in plan["blank"] if start[0] < n < stop]
        runs.append(dict(group=group, kind=h["kind"] if h else "unassigned",
                         parent=h.get("parent") if h else None, title=title,
                         first=first, stop=last+1, start=start, end=[end[0], end[2]],
                         slots=sum(slots[i][2] for i, _ in rows),
                         empty=[i for i, _ in rows if not slots[i][2]], gaps=gaps, flags=flags))
    return dict(version=VERSION, snapshot=book.snapshot, edition=book.source["edition"],
                plan=digest(plan), assignments=digest(slots), runs=runs, blank=plan["blank"],
                unplaced=[h["id"] for h in book.headings if h["id"] not in used])


def pointers(book, outline, check):
    """An ordinal can refer to another work. Return only navigation leads, never claims."""
    ensure(outline["snapshot"] == book.snapshot, "wrong_revision")
    targets = defaultdict(list)
    for h in book.headings:
        marker = CHAPTER.match(tight(h["title"])) if h["kind"] == "chapter" else None
        if marker:
            targets[marker.group()].append(h)
    runs = {r["group"]: r for r in outline["runs"]}
    for page in book.pages:
        if page.number % 16 == 1:
            check()
        positions = [i for i, c in enumerate(page.text) if not c.isspace()]
        for hit in CHAPTER.finditer(tight(page.text)):
            a, b = positions[hit.start()], positions[hit.end()-1]+1
            marker = hit.group()
            choices = targets.get(marker, [])
            if any(h["page"] == page.number and h["start"] <= a and
                   not page.text[h["start"]:a].strip() for h in choices):
                continue
            source = book.evidence([(page.number, a, b)])
            target, reason = None, "missing"
            if len(choices) > 1:
                reason = "ambiguous"
            elif choices:
                run = runs.get(choices[0]["id"])
                reason = "unverified"
                if run and not run["flags"] and run["title"]:
                    target = run["title"]
                    book.verify(target)
                    reason = "possible_destination"
            yield dict(kind="chapter_pointer", state="machine_candidate", marker=marker, reason=reason,
                       source=source, target=target, id=digest([VERSION, book.snapshot, source, target]))

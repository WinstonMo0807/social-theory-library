"""Distinguish a printed contents list from a numerical table using the actual text."""
import re
from collections import defaultdict
from hashlib import sha256


_LINE = re.compile(r"(?m)^[^\S\n]*(?P<text>\S[^\n]*?)[^\S\n]*$")
_CHAPTER = re.compile(r"第\s*(?P<n>[一二三四五六七八九十\d]+)\s*章\s*\S")
_FRONT_OR_BACK = re.compile(r"(?:序(?:言)?(?:\s+[^。！？]{1,35})?|前言|附录|译者说明|后记|参考文献)")
_COUNT = re.compile(r"(?m)^\s*(?:[Ⅰ-Ⅻ]+|[IVX]+)[.．、]\s*[^\r\n\d]{1,60}?(?:[.…·． ]+)([0-9]{1,6})[^\S\r\n]*$")
_TOTAL = re.compile(r"(?:^|\n)[ \t]*(?:总计|合计)[.…·．\s]*(?:[mM.·…． ]{1,6})?([0-9]{1,7})\s*\Z")


def _span(page, text, start, end):
    return {"page": page, "start": start, "end": end, "exact": text[start:end],
            "page_sha256": sha256(text.encode("utf-8")).hexdigest()}


def count_table(pages, number):
    """Require a reference to the table, numbered categories and their printed sum."""
    text = pages[number]
    total = _TOTAL.search(text)
    if not total or re.search(r"(?m)^\s*(?:目\s*[录錄]|Contents)\s*$", text, re.I):
        return None
    previous = pages.get(number - 1, "")
    reference = re.search(r"(?:见下表|如下表|列于下表)", previous)
    counts = list(_COUNT.finditer(text[:total.start()]))
    if not reference or len(counts) < 3 or sum(int(m[1]) for m in counts) != int(total[1]):
        return None
    start = counts[0].start() + len(counts[0].group()) - len(counts[0].group().lstrip())
    return {"start": start, "end": total.end(1),
            "table_reference": _span(number-1, previous, *reference.span()),
            "total": _span(number, text, *total.span(1)),
            "category_counts": [_span(number, text, *m.span(1)) for m in counts]}



_GROUP = re.compile(r"(?P<number>[ⅠⅡⅢⅣ]+|[IV]+)[.．、]\s*[^。！？\d]{1,24}")
_YEAR = r"(?:1[5-9]\d\d|20\d\d)"
_DATE_CELL = re.compile(rf"(?:{_YEAR}|[^\W\d_]{{1,22}}\s*[.…·．]{{1,20}}\s*(?:{_YEAR})?)")


def historical_table(text, number):
    """Prove column groups, repeated column names and dated entries in one bounded range."""
    if not any(c in text for c in ("Ⅱ", "II")):
        return None
    lines = list(_LINE.finditer(text))
    for i in range(len(lines)-7):
        groups = lines[i:i+3]
        matches = [_GROUP.fullmatch(m["text"]) for m in groups]
        normalized = {"I": "I", "II": "II", "III": "III", "Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III"}
        if [normalized.get(m["number"]) if m else None for m in matches] != ["I", "II", "III"]:
            continue
        j = i+3
        if lines[j]["text"].isdecimal():
            j += 1  # A folio can occur between labels in the scan's reading order.
        header = lines[j:j+4]
        if len(header) != 4:
            continue
        labels = [m["text"] for m in header]
        if (labels[0] != labels[1] or labels[2] != labels[3] or labels[0] == labels[2]
                or not all(re.fullmatch(r"[^\W\d_]{1,18}", label) for label in labels)):
            continue
        cells = []
        for m in lines[j+4:]:
            if not _DATE_CELL.fullmatch(m["text"]):
                break
            cells.append(m)
        if sum(bool(re.search(_YEAR, m["text"])) for m in cells) < 4 or sum(
                bool(re.search(r"[^\W\d_]", m["text"])) for m in cells) < 3:
            continue
        return {"start": groups[0].start("text"), "end": cells[-1].end("text"),
                "column_groups": [_span(number, text, *m.span("text")) for m in groups],
                "column_labels": [_span(number, text, *m.span("text")) for m in header],
                "cells": [_span(number, text, *m.span("text")) for m in cells]}
    return None


def dated_table_entry(row, tables, texts):
    number = row.get("contents_page")
    if number not in tables or not re.fullmatch(_YEAR, str(row.get("printed_label") or "")):
        return False
    proof = tables[number]
    cell_text = texts[number][proof["cells"][0]["start"]:proof["end"]]
    def key(value):
        return re.sub(r"[\s.…·．]+", "", value)
    title = str(row.get("title") or "")
    if not title:
        return False
    joined = key(title + str(row["printed_label"]))
    observed = key(cell_text)
    if joined in observed:
        return True
    # PDF layout can put cells from distinct columns on the same visual line.
    # Require every name/year pair independently within the proven table.
    pairs = re.findall(rf"[^\W\d_]+{_YEAR}", joined)
    return len(pairs) > 1 and "".join(pairs) == joined and all(pair in observed for pair in pairs)


def _chapter_number(n):
    if n.isascii() and n.isdecimal():
        return int(n)
    digits = '一二三四五六七八九'
    if n in digits and len(n) == 1:
        return digits.index(n) + 1
    tens, sep, units = n.partition('十')
    if sep and (not tens or len(tens) == 1 and tens in digits) and (not units or len(units) == 1 and units in digits):
        return 10 * (digits.index(tens) + 1 if tens else 1) + (digits.index(units) + 1 if units else 0)
    return 0


_LEADER_CHAPTER = re.compile(
    r"(?m)^(?P<title>第\s*(?P<n>[一二三四五六七八九十\d]+)\s*章[^\n]{1,84}?)(?:[.．…·]{3,}[^\S\n]*"
    r"|(?P<year>\n[12][0-9]{3})\n)[（(](?P<folio>[1-9][0-9]{0,3})[）)>][^\S\n]*$")


def printed_leader_chapters(pages, nodes):
    """Identify generated TOC rows only when a complete printed sequence matches existing body openings."""
    from .outline_gap_evidence import verified_opening
    by_page = defaultdict(list)
    for node in nodes:
        if node.get("source") == "generated_heading" and node.get("calibration_status") == "generated":
            by_page[node.get("pdf_page")].append(node)
    key = lambda title: "".join(title.split()).replace("：", ":")
    proofs, excluded, pending = [], set(), []
    for number, entries in by_page.items():
        text = pages.get(number, "")
        table = list(_LEADER_CHAPTER.finditer(text))
        if len(table) < 4 or [_chapter_number(m["n"]) for m in table] != list(range(1, len(table) + 1)):
            continue
        folios = [int(m["folio"]) for m in table]
        if folios != sorted(set(folios)):
            continue
        titles = [m["title"].strip() + (m["year"] or "") for m in table]
        first = key(titles[0])
        offsets = [p - folios[0] for p, rows in by_page.items() if isinstance(p, int) and p > number
                   and any(key(row["title"]) == first for row in rows)]
        alignments = []
        for offset in offsets:
            alignment = []
            for m, title, folio in zip(table, titles, folios):
                physical = offset + folio
                body = pages.get(physical, "")
                if not any(key(row["title"]) == key(title) for row in by_page.get(physical, [])):
                    break
                hit = verified_opening(body, title, normalize=key)
                if not hit or body[:hit[0]].strip():
                    break
                proof = {"contents": _span(number, text, *m.span()), "printed_label": str(folio),
                         "opening": _span(physical, body, *hit)}
                if m["year"]:
                    proof.update(title_before_year=m["title"].strip(), title_year=m["year"].strip())
                alignment.append(proof)
            if len(alignment) == len(table):
                alignments.append(alignment)
        if len(alignments) != 1:
            continue
        matched = set()
        for node in entries:
            title = key(node["title"])
            for i, proof in enumerate(alignments[0]):
                if title == key(proof["contents"]["exact"]) or (
                        table[i]["year"] and title == key(table[i]["title"]).rstrip("—–-")):
                    matched.add(node["id"])
        if matched:
            proofs.extend(alignments[0])
            excluded.update(matched)
            for m, proof in zip(table, alignments[0]):
                if m["year"]:
                    short = key(m["title"]).rstrip("—–-")
                    target = proof["opening"]["page"]
                    for node in by_page[target]:
                        if key(node["title"]) == short and key(pages[target]).count(short) == 1:
                            excluded.add(node["id"])
            # A digitized book may append a plain-text copy of the complete TOC.
            # A generated heading assembled from its final two entries is not a chapter.
            for p, items in by_page.items():
                if p is None or p <= alignments[0][-1]["opening"]["page"]:
                    continue
                lines = [key(line) for line in pages.get(p, "").splitlines() if line.strip()]
                positions = [i for i, line in enumerate(lines) if _CHAPTER.match(line)]
                if ("目录" not in lines or len(positions) != len(table)
                        or [lines[i] for i in positions[:-1]] != [key(t) for t in titles[:-1]]
                        or not lines[positions[-1]].startswith(key(table[-1]["title"]).rstrip("—–-"))):
                    continue
                for item in items:
                    if any(key(item["title"]) == lines[a] + lines[b] for a, b in zip(positions, positions[1:])):
                        excluded.add(item["id"])
            prior = 0
            for folio in re.finditer(r"(?m)[（(][0-9]{1,4}[）)>][^\S\n]*$", text):
                if not any(m.start() <= folio.start() < m.end() for m in table):
                    start = prior + len(text[prior:folio.start()]) - len(text[prior:folio.start()].lstrip())
                    source = _span(number, text, start, folio.end())
                    pending.append({"reason": "printed_contents_other_entry_requires_location", "page": None,
                                    "contents_page": number, "title": source["exact"], "source": source})
                prior = folio.end()
    return proofs, excluded, pending


def flat_contents(pages):
    """Match a complete, consecutively numbered chapter list to distinct later page openings."""
    lists, openings = [], defaultdict(list)
    for number, text in pages.items():
        lines = list(_LINE.finditer(text))
        if not lines:
            continue
        first = lines[1] if lines[0]['text'].isdecimal() and len(lines) > 1 else lines[0]
        chapters = [(m, _CHAPTER.match(m['text'])) for m in lines]
        numbers = [_chapter_number(match['n']) for _, match in chapters if match]
        if len(numbers) >= 4 and numbers == list(range(1, len(numbers)+1)) and all(
                len(m['text']) <= 100 and (match or _FRONT_OR_BACK.fullmatch(m['text']) or m['text'] in {'目录','目錄'})
                for m, match in chapters):
            lists.append((number, [m for m in lines if m['text'] not in {'目录','目錄'}]))
        elif len(numbers) <= 1 and (_CHAPTER.match(first['text']) or _FRONT_OR_BACK.fullmatch(first['text'])):
            openings["".join(first['text'].split())].append((number, first))
    if len(lists) != 1:
        return [], []
    number, lines = lists[0]
    proofs, pending = [], []
    for line in lines:
        title = line['text']
        printed = _span(number, pages[number], *line.span('text'))
        hits = [(n, m) for n, m in openings["".join(title.split())] if n > number]
        if len(hits) != 1:
            pending.append({"reason": "printed_sequence_opening_unresolved", "title": title, "page": None,
                            "contents_page": number, "source": printed})
            continue
        target, match = hits[0]
        proofs.append({"contents": printed, "opening": _span(target, pages[target], *match.span('text'))})
    positions = [r['opening']['page'] for r in proofs]
    if len(positions) < 4 or any(b <= a for a,b in zip(positions, positions[1:])):
        return [], []
    return proofs, pending


def source_leaf_ranges(text, table):
    """Keep a verified numerical table contiguous within the immutable page."""
    pattern = re.compile(r"\S[\s\S]*?(?=\n\s*\n|\Z)")
    bounds = [(0, len(text), "paragraph")] if table is None else [
        (0, table["start"], "paragraph"), (table["start"], table["end"], "table"),
        (table["end"], len(text), "paragraph")]
    for start, end, kind in bounds:
        if kind == "table":
            yield kind, start, end
        else:
            for match in pattern.finditer(text, start, end):
                yield kind, match.start(), match.end()

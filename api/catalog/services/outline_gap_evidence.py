"""Bind a PDF bookmark or confirmed outline entry to its immutable OCR page."""
import re
from collections import defaultdict
from itertools import islice


_TYPOGRAPHY = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "（": "(", "）": ")", "：": ":"})


def _key(text):
    return "".join(text.split()).translate(_TYPOGRAPHY)


def verified_opening(text, title, *, normalize=_key, all_matches=False):
    """Match complete opening lines only. A repeated title in prose is insufficient."""
    key = normalize(title)
    if not key:
        return [] if all_matches else None
    lines = list(islice(re.finditer(r"\S[^\r\n]*", text), 12))
    matches = set()
    for index, line in enumerate(lines[:10]):
        if line.start() > 230:
            break
        for last in lines[index:index + 3]:
            end = last.start() + len(last.group().rstrip())
            # A note marker remains in the immutable page and is not part of the title.
            if text[end - 1] in "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳" and text[end - 1] not in title:
                end = line.start() + len(text[line.start():end - 1].rstrip())
            if normalize(text[line.start():end]) == key:
                matches.add((line.start(), end))
    if all_matches:
        return sorted(matches)
    return next(iter(matches)) if len(matches) == 1 else None


def _interior_bookmark(page, title):
    """Locate a mid-page heading only when text and retained OCR layout agree."""
    from .page_geometry import normalized_bbox

    key = _key(title)
    if len(key) < 2 or getattr(page, "text_source", None) != "ocr":
        return None
    lines = [m for m in re.finditer(r"[^\s][^\r\n]*", page.text) if _key(m.group()) == key]
    if len(lines) != 1:
        return None
    blocks = [b for b in page.blocks if isinstance(b, dict) and isinstance(b.get("text"), str) and b["text"].strip()]
    candidates = [b for b in blocks if _key(b["text"]) == key]
    if len(candidates) != 1:
        return None
    block = candidates[0]
    rect = normalized_bbox(block.get("bbox"), page.geometry)
    if not rect or not (.4 <= (rect[0]+rect[2])/2 <= .6 and .1 < rect[1] < rect[3] < .9):
        return None
    others = [normalized_bbox(b.get("bbox"), page.geometry) for b in blocks if b is not block]
    if any(not r or r[1] < rect[3] and r[3] > rect[1] for r in others):
        return None
    above = max((r[3] for r in others if r[3] <= rect[1]), default=None)
    below = min((r[1] for r in others if r[1] >= rect[3]), default=None)
    clearance = max(.012, (rect[3]-rect[1])/2)
    if above is None or below is None or min(rect[1]-above, below-rect[3]) < clearance:
        return None
    if not any(r[1] == below and r[2]-r[0] >= .35 for r in others):
        return None
    line = lines[0]
    return ((line.start(), line.start()+len(line.group().rstrip())),
            {"method": "isolated_ocr_line_at_pdf_bookmark", "block_id": block.get("id"),
             "normalized_bbox": rect, "preceding_bottom": above, "following_top": below})


def resolve_bookmarked_gaps(gaps, bookmarks, by_page, starts, headings, *, confirmed_nodes=(), reviewed_pages=()):
    labels = defaultdict(list)
    for number, page in by_page.items():
        if page.printed_label:
            labels[page.printed_label].append(number)
    observations = defaultdict(list)
    for observation in bookmarks:
        if not isinstance(observation, dict):
            continue
        title, number, level = (observation.get(k) for k in ("title", "page", "level"))
        if (isinstance(title, str) and title.strip() and type(number) is int
                and number in by_page and type(level) is int and 1 <= level <= 6):
            observations[number, _key(title)].append(observation)
    confirmed = {node["id"]: node for node in confirmed_nodes if node.get("id")
                 and node.get("calibration_status") == "confirmed"
                 and node.get("source") in {"printed_contents", "manual"}}
    pending, verified = [], []
    for gap in gaps:
        number = gap.get("page")
        if number is None:
            candidates = labels.get(gap.get("printed_label"), [])
            number = candidates[0] if len(candidates) == 1 else None
        title = gap.get("title") or ""
        candidates = observations.get((number, _key(title)), [])
        formal = confirmed.get(gap.get("outline_id"))
        use_outline = (not candidates and number in reviewed_pages and formal is not None and
                       formal.get("pdf_page") == number and _key(formal.get("title", "")) == _key(title) and
                       type(formal.get("level")) is int and 1 <= formal["level"] <= 6)
        if use_outline:
            candidates = [{"title": formal["title"], "page": number, "level": formal["level"],
                           "outline_id": formal["id"], "source": formal["source"]}]
        page = by_page.get(number)
        span = verified_opening(page.text, title, normalize=_ordinal_title) if page and len(candidates) == 1 else None
        layout = None
        if (not span and page and len(candidates) == 1 and not use_outline and number in reviewed_pages
                and gap.get("reason") == "heading_text_not_unique"):
            interior = _interior_bookmark(page, title)
            if interior:
                span, layout = interior
        if not span:
            pending.append(gap)
            continue
        start, end = span
        position = starts[number] + start
        prior = [row for row in headings if row["start"] == position]
        observation = candidates[0]
        if any(_ordinal_title(row["title"]) != _ordinal_title(title) or row["level"] != observation["level"] for row in prior):
            pending.append(gap)
            continue
        receipt = {"gap": gap, ("confirmed_outline" if use_outline else "bookmark"): observation, "page": number, "start": start,
                   "end": end, "exact": page.text[start:end], "page_sha256": page.content_hash}
        if layout:
            receipt["layout"] = layout
        verified.append(receipt)
        if not prior:
            headings.append({"id": gap.get("outline_id"), "title": receipt["exact"], "level": observation["level"],
                             "pdf_page": number, "start": position, "opening_proof": receipt})
    return pending, verified


_ORDINAL = re.compile(r"^(第[〇零一二三四五六七八九十百千万0-9]+章|附录[〇零一二三四五六七八九十百0-9]+)")
_PRINTED_CHAPTER_ROW = re.compile(
    r"(?m)^[^\S\r\n]*(?P<title>第[^\S\r\n]*[〇零一二三四五六七八九十百千万0-9]+[^\S\r\n]*章[^\r\n]*?)"
    r"(?:[.．·…\t ]+|[.．·…\t ]*\r?\n(?:[ \t]*\r?\n)?[.．·…\t ]*)(?P<folio>[0-9]{1,5})[^\S\r\n]*$"
)


def omitted_printed_chapters(pages, nodes, gaps):
    """Recover missing entries from known contents pages without guessing a destination."""
    rows = [*nodes, *gaps]
    contents_pages = {row["contents_page"] for row in rows if row.get("contents_page")}
    labels = {p.page_number: p.printed_label for p in pages}
    native = defaultdict(list)
    for node in nodes:
        if node.get("pdf_page") and not node.get("contents_page"):
            native[_key(node.get("title") or "")].append(node)
    known = set()
    for row in rows:
        marker = _ORDINAL.match(_key(row.get("title") or ""))
        if marker:
            known.add((row.get("contents_page"), marker.group(), str(row.get("printed_label") or "")))
    missing = []
    for page in pages:
        if page.page_number not in contents_pages:
            continue
        for match in _PRINTED_CHAPTER_ROW.finditer(page.text):
            title, label = match.group("title").strip(), match.group("folio")
            marker = _ORDINAL.match(_key(title))
            if (page.page_number, marker.group(), label) in known:
                continue
            destinations = native[_key(title)]
            if (_key(title) != marker.group() and len(destinations) == 1
                    and labels.get(destinations[0]["pdf_page"]) == label):
                continue
            missing.append({"reason": "printed_chapter_missing_from_outline", "title": title,
                "page": None, "contents_page": page.page_number, "printed_label": label,
                "source": {"page_sha256": page.content_hash, "start": match.start("title"),
                           "end": match.end("folio"), "exact": page.text[match.start("title"):match.end("folio")]}})
    return missing


def _ordinal_title(title):
    value = _key(title)
    match = _ORDINAL.match(value)
    if match:
        return match.group() + value[match.end():].removeprefix("：").removeprefix(":")
    return value


def _contents_titles(page, gap):
    """Read only the row ending in the printed page from the retained contents page."""
    label = str(gap.get("printed_label") or "")
    if not label.isdecimal():
        return
    ending = re.compile(r"[.·…．\s]+" + re.escape(label) + r"\s*$")
    lines = list(re.finditer(r"[^\s][^\r\n]*", page.text))
    for i, line in enumerate(lines):
        match = ending.search(line.group())
        if not match:
            continue
        end = line.start() + match.start()
        for first in reversed(lines[max(0, i-2):i+1]):
            exact = page.text[first.start():end]
            title = _ordinal_title(exact)
            ordinal = _ORDINAL.match(title)
            if ordinal and len(title) > ordinal.end() and title.endswith(_ordinal_title(gap["title"])):
                yield first.start(), end, exact
                break


def _leading_preface(gap, toc, by_page, starts, headings, reviewed_pages):
    """Read a split first TOC entry paired with its physical page and printed folio."""
    label = str(gap.get("printed_label") or "")
    title = gap["title"]
    if title not in {"自序","序言","译者序","前言","再版序"} or not re.fullmatch(r"[0-9]{1,6}", label):
        return None
    lines = list(islice(re.finditer(r"\S[^\r\n]*", toc.text), 3))
    if (len(lines) != 3 or _key(lines[0].group()) not in {"目录","目錄"}
            or lines[1].group().strip() != title or lines[2].group().strip() != label):
        return None
    targets = [(number, page) for number, page in by_page.items()
               if re.fullmatch(r"[0-9]{1,6}", page.printed_label or "") and int(page.printed_label) == int(label)]
    if len(targets) != 1:
        return None
    number, page = targets[0]
    if number not in reviewed_pages or number <= gap["contents_page"]:
        return None
    heading = re.match(r"\s*(" + re.escape(title) + r")[^\S\r\n]*(?:\r?\n|$)", page.text)
    folio = re.search(r"(?:^|\n)[^\S\r\n]*(" + re.escape(label) + r")\s*\Z", page.text)
    if (not heading or not folio or not headings or min(h["level"] for h in headings) != 1
            or any(h["start"] < starts[number] + heading.start(1) or
                   (h["start"] == starts[number] + heading.start(1) and (_key(h["title"]) != title or h["level"] != 1))
                   for h in headings)):
        return None
    first, end = heading.span(1)
    return {"gap":gap, "contents":{"page":gap["contents_page"], "start":lines[1].start(),
            "end":lines[1].start()+len(title),"exact":title,"page_sha256":toc.content_hash,"printed_label":label,
            "label_start":lines[2].start(),"label_end":lines[2].start()+len(label)},
            "page":number, "start":first, "end":end, "exact":page.text[first:end], "page_sha256":page.content_hash,
            "printed_folio":{"start":folio.start(1),"end":folio.end(1),"exact":label},
            "method":"first_contents_entry_and_printed_folio"}


def _scan_folio(label):
    match = re.fullmatch(r"([0-9]{1,7})\.pdg", label or "", re.I)
    return int(match[1]) if match else None


def _bracketed_scan_opening(pages, hit, title, label):
    """A scan filename alone is insufficient. Bind a split title between two printed running heads."""
    number, start, end = hit
    target = pages[number]
    ordinal = _ORDINAL.match(title)
    lines = [line for line in target.text[start:end].splitlines() if line.strip()]
    if (_scan_folio(target.printed_label) != int(label) or target.text[:start].strip()
            or not ordinal or len(lines) < 2 or _key(lines[0]) != ordinal.group()):
        return None
    def running_head(delta):
        page = pages.get(number + delta)
        folio = int(label) + delta
        if not page or _scan_folio(page.printed_label) != folio:
            return None
        top = list(islice(re.finditer(r"\S[^\r\n]*", page.text), 2))
        if not top:
            return None
        first, numeral = _key(top[0].group()), str(folio)
        if first == numeral and len(top) == 2:
            heading, last = _key(top[1].group()), top[1]
        elif first.endswith(numeral) and not first[:-len(numeral)][-1:].isdigit():
            heading, last = first[:-len(numeral)], top[0]
        elif len(top) == 2 and _key(top[1].group()) == numeral:
            heading, last = first, top[1]
        else:
            return None
        a, b = top[0].start(), last.end()
        return {"page": page.page_number, "page_sha256": page.content_hash, "start": a, "end": b,
                "exact": page.text[a:b], "heading": heading, "folio": numeral, "scan_label": page.printed_label}

    neighbors = [running_head(-1), running_head(1)]
    if not all(neighbors):
        return None
    left, right = neighbors
    if left["heading"] == right["heading"] and left["heading"] and not _ORDINAL.match(left["heading"]):
        # Facing pages can alternate a book running head with a chapter running head.
        left, right = running_head(-2), running_head(2)
        if not left or not right:
            return None
        neighbors = [left, *neighbors, right]
    previous = _ORDINAL.match(left["heading"])
    if (not previous or previous.group() == ordinal.group() or previous.end() == len(left["heading"])
            or _ordinal_title(right["heading"]) != title):
        return None
    return {"scan_label": target.printed_label, "adjacent_running_heads": neighbors}


def _consecutive_printed_footers(pages, number, label):
    """Identify an unlabeled scan using the source folios on three adjacent pages."""
    if not re.fullmatch(r"[1-9][0-9]{0,5}", label or ""):
        return None
    receipts = []
    for delta in (-1, 0, 1):
        page = pages.get(number + delta)
        expected = str(int(label) + delta)
        if not page or page.printed_label and page.printed_label != expected:
            return None
        match = re.search(r"(?:^|\n)[^\S\r\n]*(" + expected + r")[^\S\r\n]*\s*\Z", page.text)
        if not match or not page.text[:match.start()].strip():
            return None
        receipts.append({"page": page.page_number, "page_sha256": page.content_hash,
                         "start": match.start(1), "end": match.end(1), "exact": match[1]})
    return receipts


def _neighboring_scan_level(toc, title, position, headings):
    """Require the immediately adjacent mapped headings to match the printed contents order."""
    ordered = [marker.group() for line in toc.text.splitlines()
               if (marker := _ORDINAL.match(_key(line)))]
    target = _ORDINAL.match(title).group()
    if ordered.count(target) != 1:
        return None
    index = ordered.index(target)
    if not 0 < index < len(ordered) - 1:
        return None
    before = max((h for h in headings if h["start"] < position), key=lambda h:h["start"], default=None)
    after = min((h for h in headings if h["start"] > position), key=lambda h:h["start"], default=None)
    if not before or not after or before["level"] != after["level"]:
        return None
    for row, wanted in ((before, ordered[index-1]), (after, ordered[index+1])):
        marker = _ORDINAL.match(_key(row["title"]))
        if not marker or marker.group() != wanted:
            return None
    return {"level": before["level"], "before": before["title"], "after": after["title"],
            "before_start": before["start"], "after_start": after["start"]}


def resolve_printed_openings(gaps, by_page, starts, headings, reviewed_pages):
    """Require independent complete TOC and body titles, a unique destination and a known level."""
    pending, verified = [], []
    contents_pages = {g.get("contents_page") for g in gaps}
    for gap in gaps:
        toc = by_page.get(gap.get("contents_page"))
        if toc and gap.get("reason") == "outline_target_unresolved":
            proof = _leading_preface(gap, toc, by_page, starts, headings, reviewed_pages)
            if proof:
                verified.append(proof)
                start = starts[proof["page"]] + proof["start"]
                if not any(h["start"] == start for h in headings):
                    headings.append({"id":gap.get("outline_id"), "title":proof["exact"], "level":1,
                                     "start":start, "pdf_page":proof["page"], "opening_proof":proof})
                continue
        omitted = gap.get("reason") == "printed_chapter_missing_from_outline"
        if omitted:
            witness = gap.get("source") or {}
            start, stop = witness.get("start"), witness.get("end")
            if (not toc or witness.get("page_sha256") != toc.content_hash or type(start) is not int
                    or type(stop) is not int or not 0 <= start < stop <= len(toc.text)
                    or toc.text[start:stop] != witness.get("exact")):
                pending.append(gap)
                continue
            title = gap["title"]
            marker = _ORDINAL.match(_key(title))
            matches = [(start, start+len(title), title)] if (marker and marker.end() < len(_key(title))
                      and toc.text.startswith(title, start)) else []
        else:
            matches = list(_contents_titles(toc, gap)) if toc and gap.get("reason") == "outline_target_unresolved" else []
        if len(matches) != 1:
            pending.append(gap)
            continue
        first, end, title = matches[0]
        key = _ordinal_title(title)
        if not any(number in by_page and number not in contents_pages and
                   verified_opening(by_page[number].text, title, normalize=_ordinal_title) for number in reviewed_pages):
            pending.append(gap)
            continue
        kind = "附录" if key.startswith("附录") else "章"
        sibling_levels = {h["level"] for h in headings if _ORDINAL.match(_key(h["title"])) and
                          (h["title"].lstrip().startswith("附录") == (kind == "附录"))}
        # Multiple title hits on one page are ambiguous too.
        hits = []
        for number, page in by_page.items():
            if number in contents_pages:
                continue
            opening = verified_opening(page.text, title, normalize=_ordinal_title, all_matches=True)
            hits.extend((number, *span) for span in opening)
        scan_proof = None
        if omitted:
            matches = [(hit, proof) for hit in hits if
                       (proof := _bracketed_scan_opening(by_page, hit, key, gap["printed_label"]))]
            if len(matches) == 1:
                selected, scan_proof = matches[0]
                hits = [selected]
        if len(hits) != 1 or hits[0][0] not in reviewed_pages:
            pending.append(gap)
            continue
        number, a, b = hits[0]
        page = by_page[number]
        same = [h for h in headings if h["start"] == starts[number]+a]
        levels = {h["level"] for h in same} or sibling_levels
        if scan_proof and not same and len(levels) > 1:
            neighbors = _neighboring_scan_level(toc, key, starts[number]+a, headings)
            if neighbors:
                levels = {neighbors["level"]}
                scan_proof["level_from_adjacent_chapters"] = neighbors
        printed_footers = None
        if omitted and not page.printed_label:
            printed_footers = _consecutive_printed_footers(by_page, number, gap["printed_label"])
        if (len(levels) != 1 or any(_ordinal_title(h["title"]) != key for h in same)
                or (not scan_proof and not printed_footers and (page.printed_label or omitted)
                    and page.printed_label != gap["printed_label"])):
            pending.append(gap)
            continue
        proof = {"gap": gap, "contents": {"page": gap["contents_page"], "start": first, "end": end,
                 "exact": title, "page_sha256": toc.content_hash, "printed_label": gap["printed_label"]},
                 "page": number, "start": a, "end": b, "exact": page.text[a:b], "page_sha256": page.content_hash}
        if printed_footers:
            proof["consecutive_printed_footers"] = printed_footers
        if scan_proof:
            proof["scan_folio_alignment"] = scan_proof
        verified.append(proof)
        if not same:
            headings.append({"id": gap.get("outline_id"), "title": proof["exact"], "start": starts[number]+a, "pdf_page": number,
                             "level": levels.pop(), "opening_proof": proof})
    return pending, verified

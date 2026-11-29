"""Bind printed contents to body headings using the printed folio and full title."""
import re
from collections import defaultdict

from .outline_slash_contents import printed_slash_pages

_MARKER = re.compile(r"^第[〇零一二三四五六七八九十百千万0-9]+([章节])")
_LINE = re.compile(r"\S[^\r\n]*")


def _key(text):
    return "".join(text.split())


def _folio(page):
    last = re.search(r"(?:^|\n)[^\S\n]*([0-9]{1,5})\s*\Z", page.text)
    embedded = str(page.printed_label or "")
    if last and embedded.isdecimal() and int(embedded) != int(last[1]):
        return None
    if last:
        return last[1], {"page": page.page_number, "page_sha256": page.content_hash,
                          "start": last.start(1), "end": last.end(1), "exact": last[1]}
    if embedded.isdecimal():
        return embedded, {"page": page.page_number, "pdf_label": embedded}
    return None


def printed_openings(pages):
    """Only unique matches on the designated folio. Running heads require an independent opening."""
    toc = printed_slash_pages({p.page_number: p.text for p in pages})
    if not toc:
        return []
    by_label = defaultdict(list)
    folios = {}
    for p in pages:
        folio = _folio(p)
        if folio and p.page_number not in toc:
            by_label[folio[0]].append(p)
            folios[p.page_number] = folio
    proofs = []
    parent = None
    previous_toc = None
    for contents, entries in toc.items():
        if previous_toc != contents - 1:
            parent = None
        previous_toc = contents
        for row in entries:
            title = _key(row["title"])
            marker = _MARKER.match(title)
            if marker and marker[1] == "章":
                parent = None
            label = row["printed_label"]
            if not label.isdecimal() or not marker or len(title) <= marker.end():
                continue
            hits = []
            for page in by_label.get(label, []):
                n = page.page_number
                if n <= contents:
                    continue
                adjacent = [folios.get(n+d) for d in (-1, 1)]
                neighbors = [v[1] for d,v in zip((-1,1),adjacent) if v and int(v[0]) == int(label)+d]
                if not neighbors:
                    continue
                lines = list(_LINE.finditer(page.text))
                for i, first in enumerate(lines):
                    for last in lines[i:i+4]:
                        start, end = first.start(), last.start()+len(last.group().rstrip())
                        exact = page.text[start:end]
                        if _key(exact) != title:
                            continue
                        # A split ordinal followed by its title distinguishes a chapter opener
                        # from the running title repeated at the top of later pages.
                        if marker[1] == "章" and not (_key(first.group()) == marker.group() and first != last):
                            continue
                        hits.append({"contents": row, "page": n, "start": start, "end": end,
                                     "page_sha256": page.content_hash, "exact": exact, "folio": folios[n][1],
                                     "adjacent_folios": neighbors, "level": 1 if marker[1] == "章" else 2})
            if len(hits) == 1:
                proof = hits[0]
                if marker[1] == "章":
                    parent = (proof["page"], proof["start"], title)
                elif parent and parent[:2] < (proof["page"], proof["start"]):
                    proof["chapter"] = parent
                else:
                    continue
                proofs.append(proof)
    return proofs


def apply_openings(proofs, headings, gaps, starts):
    accepted = []
    for proof in proofs:
        pos = starts[proof["page"]] + proof["start"]
        title = _key(proof["exact"])
        same = [h for h in headings if h["start"] == pos]
        if any(_key(h["title"]) != title or h["level"] != proof["level"] for h in same):
            continue
        if "chapter" in proof:
            page, offset, name = proof["chapter"]
            parent = max((h for h in headings if h["start"] < pos and h["level"] < proof["level"]),
                         key=lambda h:h["start"], default=None)
            if not parent or (parent["start"], _key(parent["title"])) != (starts[page]+offset, name):
                continue
        if not same:
            headings.append({"id": None, "title": proof["exact"], "pdf_page": proof["page"],
                             "level": proof["level"], "start": pos, "opening_proof": proof})
        accepted.append(proof)
    def resolves(gap, proof):
        row = proof["contents"]
        if gap.get("contents_page") != row["contents_page"]:
            return False
        title = _key(gap.get("title") or "")
        label = str(gap.get("printed_label") or "")
        if gap.get("reason") not in {"printed_slash_heading_missing_from_outline","outline_target_unresolved"}:
            return False
        return ((title, label) == (_key(row["title"]), row["printed_label"])
                or bool(row["additional_digits"] and title.replace("／","/") == _key(row["title"])+"/"+row["printed_label"]
                        and label == row["additional_digits"]))
    return [gap for gap in gaps if not any(resolves(gap, proof) for proof in accepted)], accepted

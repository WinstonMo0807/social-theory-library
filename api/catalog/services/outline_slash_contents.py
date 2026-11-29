"""Read printed title/folio pairs only within an attested run of contents pages."""
import re
from hashlib import sha256

_ORDINAL = r"第[〇零一二三四五六七八九十百千万0-9]+[章节篇部]"
_MARKER = re.compile(rf"^{_ORDINAL}$")
_HEADING = re.compile(rf"^(?:{_ORDINAL}|前言$|序言$|后记$|附录$|译后感言$)")
_LINE = re.compile(r"(?m)^[^\S\n]*(?P<text>\S[^\n]*?)[^\S\n]*$")
_CONTENTS = re.compile(r"(?m)^\s*目\s*[录錄]\s*$")
SLASH_ENTRY = re.compile(r"^(?P<title>[^/／\n]{0,180}?)[ \t]*[/／][ \t]*(?P<label>\d{1,5}|[Ⅰ-ⅫIVXLCDM]{1,10})(?:[ \t]+(?P<extra>\d{1,5}))?[ \t]*$")


def printed_slash_pages(texts):
    result = {}
    for number in sorted(texts):
        text = texts[number]
        if ("/" not in text and "／" not in text) or not (_CONTENTS.search(text) or number - 1 in result):
            continue
        entries = []
        prev = None
        for line in _LINE.finditer(text):
            value = line["text"].strip()
            match = SLASH_ENTRY.fullmatch(value)
            if match:
                start = line.start("text")
                title = match["title"].strip()
                if prev and _MARKER.fullmatch(prev["text"]) and title and not _HEADING.match(title):
                    title = prev["text"] + title
                    start = prev.start("text")
                if _HEADING.match(title):
                    end = line.end("text")
                    entries.append({"title": title, "printed_label": match["label"], "contents_page": number,
                                    "additional_digits": match["extra"] or "", "source": {
                                        "start": start, "end": end, "exact": text[start:end]}})
            prev = line
        if sum(bool(re.match(_ORDINAL, e["title"])) for e in entries) < (2 if number - 1 in result else 3):
            continue
        digest = sha256(text.encode()).hexdigest()
        for entry in entries:
            entry["source"]["page_sha256"] = digest
        result[number] = entries
    return result


def missing_slash_rows(pages, nodes, gaps):
    texts = {p.page_number: p.text for p in pages}
    slash = printed_slash_pages(texts)
    def identity(row):
        return row.get("contents_page"), "".join(str(row.get("title") or "").split()), str(row.get("printed_label") or "")
    known = {identity(row) for row in [*nodes, *gaps]}
    labels = {p.page_number: str(p.printed_label or "") for p in pages}
    observed = {(identity(n)[1], labels[n["pdf_page"]]) for n in nodes if n.get("pdf_page") in labels
                and n.get("calibration_status") in {"native", "confirmed", "matched"} and labels[n["pdf_page"]]}
    missing = []
    for entries in slash.values():
        for row in entries:
            if identity(row) in known or (identity(row)[1], row["printed_label"]) in observed:
                continue
            missing.append({**row, "reason": "printed_slash_heading_missing_from_outline", "page": None})
    return missing

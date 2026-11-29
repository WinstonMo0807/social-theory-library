"""Derive reading groups from immutable page headings without changing the document tree."""
import re
from bisect import bisect_right
from collections import Counter


_MARKER = re.compile(
    r"(?:第\s*[零〇一二三四五六七八九十百千两\d]+\s*[章讲篇]|(?:chapter|lecture)\s+(?:\d+|[IVXLCDM]+))",
    re.IGNORECASE,
)
_BACK = {"索引", "人名索引", "主题索引", "附录", "后记", "Index", "Appendix", "Afterword"}


def _lines(text):
    return list(re.finditer(r"(?m)^[^\S\n]*(\S[^\n]*?)[^\S\n]*$", text))


def observed_boundaries(pages):
    """Accept a standalone, unique opening marker. Recover subtitles only with independent text support."""
    rows = []
    for page, text in pages:
        lines = _lines(text)
        opening = next((i for i, line in enumerate(lines[:3]) if not line[1].strip().isdigit()), None)
        if opening is None:
            continue
        line = lines[opening]
        title = line[1].strip()
        if not (_MARKER.fullmatch(title) or title in _BACK):
            continue
        if sum(bool(_MARKER.match(item[1].strip())) for item in lines) > 1:
            continue
        rows.append((page, line.start(1), title, lines[opening+1:opening+4], text))
    counts = Counter(re.sub(r"\s+", "", row[2]).casefold() for row in rows)
    # Heading repetitions in a table of contents or running head can corroborate
    # a multi-line title, but never establish its opening page.
    title_lines = set()
    for _, text in pages:
        for line in text.splitlines():
            line = re.sub(r"\s+", "", line)
            if len(line) <= 100 and _MARKER.match(line):
                title_lines.add(re.sub(r"\d+$", "", line))
    result = {}
    for page, start, marker, following, text in rows:
        compact = re.sub(r"\s+", "", marker)
        if counts[compact.casefold()] != 1:
            continue
        end = start + len(marker)
        joined = compact
        for line in following:
            joined += re.sub(r"\s+", "", line[1])
            if len(joined) > 100:
                break
            if joined in title_lines:
                end = line.end(1)
        result[page, start] = {"kind": "observed_heading", "title": text[start:end],
                               "page_number": page, "start": start, "end": end}
    return result


def reading_groups(structure, entries, locked):
    if structure.coverage.get("structure_status") == "mapped":
        return entries
    pages = list(structure.document_revision.page_snapshots.order_by("page_number").values_list("page_number", "text"))
    boundaries = observed_boundaries(pages)
    keys = sorted(boundaries)

    def group(page, offset):
        index = bisect_right(keys, (page, offset)) - 1
        if index >= 0:
            return boundaries[keys[index]]
        first = 1 + 8 * ((page - 1) // 8)
        return {"kind": "page_range", "first_page": first, "last_page": min(first+7, pages[-1][0]),
                "title": "页范围（章节待核）"}

    mapped_groups = {e["group"].get("node_id") for e in entries
                     if e["group"].get("kind") in {"chapter", "section", "part"}}
    result = []
    for entry in entries:
        original = entry["group"]
        if original.get("kind") in {"part", "chapter", "section"} and (
                _MARKER.match(original.get("title", "")) or structure.parser == "human_outline_remap"
                or (original.get("title") and (len(mapped_groups)>1 or not keys))):
            result.append(entry)
            continue
        partition = []
        for row in entry["ranges"]:
            page = row["page_number"]
            cuts = [row["start"], *(k[1] for k in keys[bisect_right(keys, (page, row["start"])):
                    bisect_right(keys, (page, row["end"]-1))]), row["end"]]
            for start, end in zip(cuts, cuts[1:]):
                label = group(page, start)
                if not partition or partition[-1][0] != label:
                    partition.append((label, []))
                partition[-1][1].append({**row, "start": start, "end": end,
                                         "text": row["text"][start-row["start"]:end-row["start"]]})
        if entry["unit"] in locked:
            labels = [label for label, _ in partition]
            result.append({**entry, "group": labels[0] if len(labels) == 1 else
                           {"kind": "mixed", "title": "跨界原窗口", "boundaries_in_order": labels}})
            continue
        for index, (label, ranges) in enumerate(partition):
            result.append({**entry, "source_outline_path":entry["chapter_path"], "unit": entry["unit"] if index == 0 else None,
                           "group": label, "chapter_path": [label["title"]], "ranges": ranges,
                           "completed_node_ids": entry["completed_node_ids"] if index == len(partition)-1 else []})
    return result

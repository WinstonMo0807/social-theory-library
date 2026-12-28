"""Bind image checks to cited fragments, distinguishing neighbouring text and exact-layer pieces."""
from collections import Counter

from ..academic_reading import ensure, digest

VERSION = "scan-excerpts-1"
STATUS = "scan-excerpts.status.jsonl"
STATES = {"same", "spaces", "different", "segmentation", "not_aligned"}


def bind(book, case, rows, witnesses, selections):
    """Count each block once by (page, block). A word cannot inherit another cell's status."""
    ref = case["ref"]
    book.verify(ref)
    ensure(len(rows) == len(ref["segments"]), "missing_segment")
    pieces, found, used, selected_layer = [], {}, set(), set()
    for j, (row, segment) in enumerate(zip(rows,ref["segments"],strict=True)):
        page = segment["page_id"]
        ensure(row["ref"] == ref["id"] and row["snapshot"] == book.snapshot and row["part"] == j
               and row["page_id"] == page and row["page"] == segment["page_number"]
               and not row["visual_confirmation"] and row["semantic_acceptance"] is None, "moved_segment")
        if row["state"] in ("exact","exact_after_margins"):
            ensure(row["boxes"] and row["end"]-row["start"] == segment["end"]-segment["start"],
                   "bad_layer")
            pieces.append(dict(number=row["page"], source="layer", counts={}))
            continue
        ensure(row["state"]=="block_hint" and row["blocks"] and row["source"]=="ocr"
               and not row["character_positions"], "no_blocks")
        image = witnesses[page]
        ensure(image["snapshot"]==book.snapshot and image["page"]==page
               and image["content"]==book.pages[row["page"]-1].checksum
               and image["approved"] is False and image["visual_review"] is None, "wrong_image")
        cells = {}
        for block in row["blocks"]:
            bid = block["id"]
            state = image["states"].get(bid)
            ensure(state in STATES and bid not in cells, "missing_cell")
            cells[bid] = state
            found[page, bid] = state
        pieces.append(dict(number=row["page"], source="scan", counts=dict(Counter(cells.values()))))
    for _, _, rid, _ in case["uses"]:
        mid, locators = selections[rid]
        ensure(mid == ref["id"] and locators, "wrong_excerpt")
        for j, source, payload in locators:
            ensure(type(j) is int and 0 <= j < len(rows) and pieces[j]["source"]==source, "wrong_piece")
            if source=="scan":
                ensure(payload and set(payload) <= {b["id"] for b in rows[j]["blocks"]}, "wrong_cell")
                used.update((rows[j]["page_id"], k) for k in payload)
            else:
                selected_layer.add(rid)
    return dict(case=digest(case), snapshot=book.snapshot, pieces=pieces, layer_uses=len(selected_layer),
                counts=dict(Counter(found.values())), selected=dict(Counter(found[b] for b in used)),
                visual_review=None, approved=False)


def describe(data, book, case):
    ensure(data["case"] == digest(case) and data["snapshot"] == book.snapshot
           and data["approved"] is False and data["visual_review"] is None, "outdated_image_check")

    def counts(values):
        c = Counter(values)
        ensure(c.keys() <= STATES and all(type(v) is int and v>0 for v in c.values()), "unknown_result")
        return (f'共 {sum(c.values())} 块，逐字相同 {c["same"]}，仅空白差异 {c["spaces"]}，'
                f'文字差异 {c["different"]}，分块不同 {c["segmentation"]}，未对位 {c["not_aligned"]}')

    lines = []
    for row, seg in zip(data["pieces"],case["ref"]["segments"],strict=True):
        ensure(row["number"]==seg["page_number"] and row["source"] in ("layer","scan"), "wrong_page")
        detail = "此段与文字层逐字对应" if row["source"]=="layer" else "原句涉及"+counts(row["counts"])
        lines.append(f'第 {row["number"]} 页 · {detail}。')
    if case["uses"]:
        if data["selected"]:
            lines.append("直接选段涉及的扫描块（去重）"+counts(data["selected"])+"。")
        if data["layer_uses"]:
            lines.append(f'另有 {data["layer_uses"]} 个选段涉及文字层。')
    else:
        lines.append("未直接选用这句。")
    lines.append("两次识别比较的是整块。块内差异可能落在选段之外，须看原图判断文字、行列和页间衔接。")
    return "\n".join(lines)

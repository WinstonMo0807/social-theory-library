"""Shallow layout review before automatic knowledge reuse. This never removes a raw-text hit."""
from collections import Counter, defaultdict

from ..academic_reading import digest, ensure
from . import book_review, scan_layout

VERSION = "scan-queue-1"
INDEX = "cd3cf0b31b5d53fb9bb9247fe4877c61c36440874165c5bd55c45608cc4bef02"
VISION = "dfcf17c476dd786d5172b472564fcf2548efed0ac4d6412a6ad0680e941a4be4"


def current(book, archive, check, *, referenced=None):
    """Rebind the selected pages to the original version and current geometry, not just a page number."""
    from catalog.models import RevisionPage
    index = archive(INDEX)
    ensure(index["protocol"] == scan_layout.VERSION, "wrong_rule")
    ed = book.source["edition"]
    result = archive(index["editions"][ed])
    ensure(result["snapshot"] == book.snapshot and result["edition"] == ed
           and result["programs"] == index["programs"], "other_edition")
    found = {}
    snapshots = RevisionPage.objects.filter(document_revision_id=book.source["rev"])
    if referenced is not None:
        snapshots = snapshots.filter(pk__in=list(referenced))
    else:
        snapshots = snapshots.filter(text_source="ocr")
    for i, snap in enumerate(snapshots.order_by("page_number").iterator(chunk_size=16)):
        if i % 12 == 0:
            check()
        row = scan_layout.inspect(book, snap)
        old = result["rows"].get(row["page"])
        ensure((row["state"] == "outside" and old is None) or old == row, "layout_changed")
        found[row["page"]] = row
    ensure(found.keys() == (set(referenced) if referenced is not None else result["rows"].keys()),
           "missing_layout")
    return found


def evidence(review, records, archive, check):
    used = {s["page_id"] for r in records for ref in r["context"] for s in ref["segments"]}
    pages = current(review.book, archive, check, referenced=used)
    cases = scan_layout.risks(review, records, pages, check)
    return cases, pages


def blocked(cases):
    """Withhold downstream reuse of each affected interpretation, never the source itself."""
    return {uid for case in cases.values() for uid, role, rid, flags in case["uses"]}


def early_page_alerts(book, pages, query, check):
    """Show the initial recurring row as separated fragments. Do not concatenate cells into prose."""
    for pid, row in pages.items():
        check()
        n = row["number"]
        page = book.pages[n-1]
        if row["state"] in {"no_signal", "outside"} or not page.text.strip():
            continue
        if query and query != str(n) and query not in page.text:
            continue
        if row["state"] == "columns":
            text = f'有 {len(row["rows"])} 行出现重复横向间隔。下列为其中一行的独立文字块，需看原页判断栏序和表头。'
            chosen = row["rows"][0]
            if query and query != str(n):
                chosen = next((group for group in row["rows"] if any(
                    query in page.text[a:b] for a,b in group)), chosen)
            refs = [(book.evidence([(n, a, b)]), f"同一行候选 · 第 {i} 块")
                    for i, (a, b) in enumerate(chosen, 1)]
            label = "核实栏序"
        else:
            reasons = {"geometry":"坐标系无法验证", "blocks":"文字块不完整或次序不明",
                       "bounds":"文字块超出页面或坐标无效", "text":"文字块与整页修订不一致"}
            label = "坐标待查"
            text = reasons[row["state"]] + "。这里只列页首文字帮助辨认，不推断读序。"
            refs = [(book.evidence([(n, 0, min(120, len(page.text)))]), "页首")]
        yield dict(id=digest([VERSION, INDEX, pid]), kind=f"PDF 第 {n} 页 · {label}",
                   text=text, evidence=refs)


def cards(review, cases, pages, query, witnesses, check):
    for mid, case in sorted(cases.items(), key=lambda kv:(
            not kv[1]["flagged"], -len({r[0] for r in kv[1]["uses"]}),
            kv[1]["ref"]["segments"][0]["page_number"], kv[1]["ref"]["segments"][0]["start"])):
        check()
        ref = case["ref"]
        quote = "".join(review.book.verify(ref))
        selected = defaultdict(list)
        for uid, role, rid, alerts in case["uses"]:
            selected[uid].append(book_review.ROLES[role])
        entries = [(uid, review.entries[uid]["unit"]["statement"]) for uid in selected]
        if query and query not in quote and not any(query in text for uid, text in entries) and not any(
                query == str(s["page_number"]) for s in ref["segments"]):
            continue
        lines, counts = [], Counter()
        if case["flagged"]:
            lines.append("初读标为原文异常。")
        for pid, reason in case["alerts"]:
            page = pages[pid]["number"]
            explanation = {"same_row":"同一原句包含横向分开的文字块",
                           "column_area":"原句经过可能分栏的区域",
                           "layout_unknown":"现有信息无法核定栏序"}[reason]
            lines.append(f"第 {page} 页 · {explanation}。")
        for s in ref["segments"]:
            pid = s["page_id"]
            if pid in witnesses:
                w = witnesses[pid]
                ensure(w["content"] == pages[pid]["checksum"] and w["layout"] == pages[pid]["geometry"]
                       and w["snapshot"] == review.book.snapshot and w["page"] == pid, "changed_witness")
                counts.update(w["states"].values())
        if counts:
            total = sum(counts.values())
            lines.append(f'所涉复查页共 {total} 块。两次识别逐字相同 {counts["same"]} 块，'
                         f'一对一有差异 {counts["different"]+counts["spaces"]} 块，'
                         f'其余 {counts["segmentation"]+counts["not_aligned"]} 块无法直接比较。仍须核图。')
        for i, (uid, statement) in enumerate(entries, 1):
            usage = "、".join(f"{r} {n} 处" for r,n in Counter(selected[uid]).items())
            lines.append(f"释义 {i} · {usage} · {statement}")
        yield dict(id=digest([VERSION, mid, case]), kind=f'核对原图 · {len(entries)} 份释义 · {len(case["uses"])} 处选段',
                   text="\n".join(lines), evidence=[(ref, "原修订中的分句 · 按物理页核读")])


def observations(pages, archive):
    out = {}
    index = archive(VISION)
    for pid in pages.keys() & index["pages"].keys():
        tag, stamp = index["pages"][pid]
        reply = archive(tag, stamp)
        ensure(reply["program"] == index["program"], "wrong_tool")
        out[pid] = reply["result"]
    return out

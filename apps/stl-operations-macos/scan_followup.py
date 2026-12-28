"""Add the other interpretations exposed to a source without making them citations."""
from collections import defaultdict

from catalog.services.academic_reading import digest, ensure
from catalog.services.research import scan_queue, scan_excerpts

VERSION = "scan-uses-3"


def results(status, layout, source, knowledge, archive):
    """A missing or stale comparison cannot replace even the original whole-page notice."""
    if not status or status.get("source") != source or layout.get("source") != source:
        return None
    report = archive(status["checkpoint"])
    ensure(status["state"] == "image_comparison" and report["version"]==scan_excerpts.VERSION
           and report["source"] == source and report["index"]==scan_queue.INDEX
           and report["approved"] is False and report["published"] is False, "invalid_scan_report")
    if (report["knowledge"], report["layout"]) != (knowledge, layout["checkpoint"]):
        return None
    ensure(layout["knowledge"] == knowledge and layout["state"] == "private_layout_trial", "stale_layout")
    return report["cases"]


def annotated(review, packets, cases, pages, query, witnesses, check, *, excerpts=None):
    touched, cited = defaultdict(dict), defaultdict(set)
    for packet in packets:
        check()
        for entry in packet["entries"]:
            uid = entry["unit"]["id"]
            if uid not in review.entries:
                continue
            selected = {p["parent"]["id"] for p in entry["selected"]}
            for mid in selected & cases.keys():
                cited[mid].add(uid)
            for ref in packet["context"]:
                mid = ref["id"]
                if mid in cases and mid not in selected:
                    ensure(cases[mid]["ref"] == ref, "changed_input")
                    touched[mid][uid] = entry["unit"]["statement"]
    for card in scan_queue.cards(review, cases, pages, "", witnesses if excerpts is None else {}, check):
        ref, _ = card["evidence"][0]
        mid = ref["id"]
        direct = {v[0] for v in cases[mid]["uses"]}
        other = touched[mid]
        ensure(not direct & other.keys(), "duplicate_role")
        ensure(direct == cited[mid], "changed_roles")
        if query and not any(query == str(s["page_number"]) for s in ref["segments"]):
            if query not in "".join(review.book.verify(ref)) and not any(
                    query in review.entries[u]["unit"]["statement"] for u in direct | other.keys()):
                continue
        text = card["text"]
        details = None
        if excerpts is not None:
            ensure(mid in excerpts, "missing_excerpts")
            details = excerpts[mid]
            text += "\n\n"+scan_excerpts.describe(details, review.book, cases[mid])
        else:
            text += "\n本次进度暂无逐选段核图结果。"
        if other:
            text += "\n\n以下释义的输入中有这句话，未选作引据。如原文有变需复查，尚不能确认它改变了判断。"
            for i, statement in enumerate(other.values(), 1):
                text += f"\n语境 {i} · {statement}"
        yield dict(card, id=digest([VERSION, card["id"], sorted(other), details]), text=text,
                   kind=f"核对原图 · 直接选用 {len(direct)} 份（{len(cases[mid]['uses'])} 处） · 仅作语境 {len(other)} 份")

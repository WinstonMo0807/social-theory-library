"""Map physical checks back to the actual subranges selected by the private drafts.

This is a read-only audit of archived positions, never a source of approval or new coordinates.
"""
from collections import Counter
from pathlib import Path

from books.knowledge import reopen
from books.verify_boxes import HINTS, PHYSICAL
from contexts.session import protected, safe
from d2_discourse_plan import valid, key, sha
from d2_ordered_units import BASE, desk
from d2_ordered_wiki import sources
from d2_scholar_trial import limited

MARGINS = "25244c9b4c9d6c90a81eb79b552c731097fde38db54f7d35b12d6372116edf66"


def trace(book, ref, parent, rows, fallback, corrections):
    """Match by page ID and interval, never by the words alone."""
    book.verify(ref)
    book.verify(parent)
    valid(len(rows) == len(parent["segments"]), "incomplete")
    mapped = []
    for seg in ref["segments"]:
        candidates = [(j, p) for j, p in enumerate(parent["segments"])
                      if p["page_id"] == seg["page_id"] and p["start"] <= seg["start"]
                      and seg["end"] <= p["end"]]
        valid(len(candidates) == 1, "outside_parent")
        j, p = candidates[0]
        row = rows[j]
        if row["state"] != "exact":
            row = fallback[str(j)]
            if row["state"] == "text":
                row = corrections[str(j)]
        valid(row["page_id"] == seg["page_id"] and row["ref"] == parent["id"]
              and row["part"] == j and row["snapshot"] == book.snapshot, "wrong_page")
        a, b = seg["start"], seg["end"]
        text = book.pages[seg["page_number"]-1].text
        if row["state"] == "block_hint":
            valid(row["source"] == "ocr" and not row["character_positions"], "wrong_hint")
            cursor, block_ids = a, []
            for block in row["blocks"]:
                lo, hi = max(a, block["span"][0]), min(b, block["span"][1])
                if lo < hi:
                    valid(cursor <= lo and not text[cursor:lo].strip(), "block_gap")
                    if text[lo:hi].strip():
                        block_ids.append(block["id"])
                    cursor = hi
            valid(block_ids and not text[cursor:b].strip(), "short_blocks")
            mapped.append([j, "scan", block_ids])
        else:
            valid(row["state"] in {"exact", "exact_after_margins"} and row["boxes"]
                  and row["end"]-row["start"] == p["end"]-p["start"], "bad_layer")
            offset = row["start"]-p["start"]
            mapped.append([j, "layer", [a+offset, b+offset]])
    return mapped


def run(check, store):
    import ordered_desk as ui
    from catalog.services.research import book_review as review
    watch, _ = limited(store, check)
    items, access, _, _, preview, events, off, fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/review.STATUS)
    visible = review.active(source, head, ui.artifact(head["checkpoint"]))
    raw, hints, margins = [ui.artifact(uid) for uid in (PHYSICAL, HINTS, MARGINS)]
    gaps = ui.artifact(raw["scope"])
    valid(len(items) == 58 and receipt["origin"]["preview"] == preview and
          receipt["origin"]["edits"] == key(events) and gaps["source"] == source["checkpoint"]
          and gaps["knowledge"] == head["checkpoint"] and hints["scope"] == margins["scope"] == PHYSICAL
          and margins["previous"] == HINTS, "stale")
    uses, selections, flags, kinds, articles = {}, {}, Counter(), Counter(), Counter()
    scans, flagged = set(), set()
    for item in items:
        watch()
        ed = item["edition"]
        if ed not in raw["files"]:
            continue
        fresh()
        book, records, _, _ = reopen(item, access, ui.artifact(receipt["books"][ed]), watch)
        valid(book.snapshot == raw["files"][ed][0] and book.source["asset_hash"] == raw["files"][ed][3]
              and not set(raw["files"][ed][1:3]).intersection(off), "changed_asset")
        view = review.EditionReview(book, records, visible, watch)
        for uid, entry in view.entries.items():
            watch()
            valid(uid not in uses and uid not in off, "duplicate")
            uses[uid] = []
            for selected in entry["selected"]:
                parent, ref, role = selected["parent"], selected["ref"], selected["role"]
                mid, rid = parent["id"], ref["id"]
                pos = gaps["positions"][mid]
                valid(mid not in off and rid not in off and pos[0] == ed and pos[1] not in off
                      and key("".join(book.verify(parent))) == pos[-1] and
                      not any(p["page_id"] in off for p in parent["segments"]), "stale_selection")
                spans = trace(book, ref, parent, raw["results"][mid],
                              hints["results"].get(mid, {}), margins["results"].get(mid, {}))
                info = [mid, spans]
                valid(selections.setdefault(rid, info) == info, "changed_dependency")
                scan = any(s[1] == "scan" for s in spans)
                if scan:
                    scans.add(rid)
                kinds["scan" if scan else "layer"] += 1
                uses[uid].append([rid, role])
                if pos[2] == "anomaly":
                    flagged.add(uid)
                    flags[role] += 1
            concern = [role for rid, role in uses[uid] if rid in scans]
            articles["scans" if concern else "layer_only"] += 1
            if "supports" in concern:
                articles["scan_support"] += 1
        del book, view, records
    fresh()
    valid(uses.keys() == visible and flagged == set(gaps["affected"]) and
          ui.compilation(ui.latest())[0] == source and desk.last(BASE/review.STATUS) == head, "different_set")
    totals = dict(drafts=len(uses), citations=sum(kinds.values()), distinct=len(selections),
                  distinct_scans=len(scans), flagged=len(flagged))
    obj = dict(protocol="physical-uses-1", scope=MARGINS, totals=totals, drafts=dict(articles),
               roles_flagged=dict(flags), citations=dict(kinds), uses=uses, evidence=selections,
               program=sha(Path(__file__)), academic_acceptance=None)
    uid = key(obj)
    store.put(uid, obj)
    valid(store.get(uid) == obj, "missing_report")
    print(uid, totals, dict(articles), dict(kinds), dict(flags))


if __name__ == "__main__":
    safe(lambda:protected("physical-uses", False, run))

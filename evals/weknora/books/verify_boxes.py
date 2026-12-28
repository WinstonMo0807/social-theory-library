"""Check revision block hints only for physical segments lacking exact glyph positions."""
from collections import Counter, defaultdict
from pathlib import Path

from books.knowledge import reopen
from books.verify_physical import verified, render
from contexts.session import protected, safe
from d2_discourse_plan import valid, key, sha
from d2_ordered_units import BASE, desk
from d2_ordered_wiki import sources
from d2_scholar_trial import limited

PHYSICAL = "783d013786350f18f4ac10578b7797ffa79b81f745cea3a415a8fa2200fc48ce"


HINTS = "84dbc5602571f15697941a19b0237d9d57dac5b3cbcf1eab1b36a4eb14f4a587"


def run(check, store, *, margins=False):
    import fitz
    import ordered_desk as ui
    from catalog.models import Asset, RevisionPage
    from catalog.services.research import revision_boxes as boxes, book_review
    watch, budget = limited(store, check)
    items, access, _, _, preview, events, off, fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    prior = ui.artifact(PHYSICAL)
    old = ui.artifact(HINTS) if margins else None
    if margins:
        from catalog.services.research.physical_quotation import Layer
        valid(old["scope"] == PHYSICAL and key(old) == HINTS, "wrong_previous")
    gaps = ui.artifact(prior["scope"])
    head = desk.last(BASE/book_review.STATUS)
    visible = book_review.active(source, head, ui.artifact(head["checkpoint"]))
    valid(len(items) == 58 and receipt["origin"]["preview"] == preview
          and receipt["origin"]["edits"] == key(events) and gaps["source"] == source["checkpoint"]
          and gaps["knowledge"] == head["checkpoint"] and fitz.VersionBind == prior["fitz"],
          "changed_reading")

    def current():
        fresh()
        valid(desk.last(BASE/book_review.STATUS) == head
              and ui.compilation(ui.latest())[0] == source, "moved")

    pending = defaultdict(lambda: defaultdict(list))
    for mid, rows in prior["results"].items():
        for j, row in enumerate(rows):
            if row["state"] != "exact":
                if margins and old["results"][mid][str(j)]["state"] != "text":
                    continue
                pending[gaps["positions"][mid][0]][row["page"]].append((mid, j))
    hints, done, segments, profile = defaultdict(dict), set(), Counter(), Counter()
    for n, item in enumerate(items, 1):
        ed = item["edition"]
        if ed not in pending:
            continue
        current()
        book, records, _, _ = reopen(item, access, ui.artifact(receipt["books"][ed]), watch)
        refs = {}
        for r in records:
            valid({e["unit"]["id"] for e in r["entries"]} <= visible and r["id"] not in off, "inactive")
            context = {p["id"]:p for p in r["context"]}
            for c in r["coverage"]:
                mid = c["id"]
                valid(mid not in refs and gaps["positions"][mid][:2] == [ed, r["id"]], "moved_ref")
                refs[mid] = context[mid]
        asset = Asset.objects.get(pk=item["asset"], edition_id=ed, kind=Asset.Kind.NORMALIZED)
        parent = Asset.objects.get(pk=asset.source_asset_id, edition_id=ed, kind=Asset.Kind.ORIGINAL)
        valid(str(parent.pk) not in off and str(asset.pk) not in off and prior["files"][ed] ==
              [book.snapshot, str(asset.pk), str(parent.pk), asset.sha256, len(book.pages)], "inactive_asset")
        original, stamp = verified(parent, book, watch)
        with fitz.open(str(original)) as pdf:
            valid(pdf.is_pdf and not pdf.needs_pass and pdf.page_count == len(book.pages), "wrong_pdf")
            for number, pairs in sorted(pending[ed].items()):
                watch()
                page = pdf[number-1]
                pid = book.pages[number-1].key
                saved = prior["pages"][pid]
                valid(pid not in off and pid not in done and saved["source"] == ed
                      and saved["physical"] == number and saved["rotation"] == page.rotation
                      and render(page, watch) == saved["render"], "changed_render")
                snap = RevisionPage.objects.get(pk=pid, document_revision_id=item["rev"])
                done.add(pid)
                if margins:
                    layer = Layer.from_page(page)
                    valid(key(layer.text) == saved["layer"], "changed_layer")
                for mid, j in pairs:
                    watch()
                    prev = prior["results"][mid][j]
                    ref = refs[mid]
                    valid(mid not in off and prev["page_id"] == pid and j == prev["part"]
                          and prev["snapshot"] == book.snapshot and prev["ref"] == mid
                          and key("".join(book.verify(ref))) == gaps["positions"][mid][-1], "wrong_position")
                    row = boxes.locate(book, ref, j, snap, page)
                    if margins:
                        valid(row == old["results"][mid][str(j)], "different_previous")
                        row = boxes.margin_layer(book, ref, j, snap, page, layer)
                        if row["character_positions"]:
                            valid(row["boxes"] and book.verify(ref)[j] == layer.text[row["start"]:row["end"]],
                                  "wrong_glyphs")
                    valid(row["page_id"] == pid and row["character_positions"] == (row["state"] == "exact_after_margins")
                          and bool(row["blocks"]) == (row["state"] == "block_hint")
                          and str(j) not in hints[mid], "invalid_hint")
                    hints[mid][str(j)] = row
                    segments[row["state"]] += 1
                    profile[(prev["state"], snap.text_source, row["state"])] += 1
                del snap, page
        current()
        valid(original.stat() == stamp, "file_replaced")
        del refs, book, records
        budget.measure(0, "boxes")
        print("edition", n, "pages", len(pending[ed]), flush=True)
    current()
    valid(len(done) == sum(map(len, pending.values())), "missed_page")
    totals, anomalies = Counter(), Counter()
    if margins:
        valid(sum(map(len, hints.values())) == old["segments"]["text"], "incomplete_recheck")
    blocks, flagged = set(), set()
    for mid, rows in prior["results"].items():
        watch()
        fallback = []
        for j, r in enumerate(rows):
            if r["state"] == "exact":
                continue
            hint = hints.get(mid, {}).get(str(j))
            if margins and hint is None:
                hint = old["results"][mid][str(j)]
                valid(hint["state"] == "block_hint", "unknown_previous")
            if not hint["character_positions"]:
                fallback.append(hint)
        partial = any(not r["blocks"] for r in fallback)
        state = "page_only" if partial else ("review_hint" if fallback else "exact")
        cross = len({r["page"] for r in rows}) > 1
        stat = Counter({state:1, "cross_"+state:int(cross)})
        subset = {(r["page_id"], b["id"]) for r in fallback for b in r["blocks"]}
        blocks.update(subset)
        totals.update(stat)
        if gaps["positions"][mid][2] == "anomaly":
            anomalies.update(stat)
            flagged.update(subset)
    totals.update(pages_checked=len(done), distinct_blocks=len(blocks))
    anomalies["distinct_blocks"] = len(flagged)
    obj = dict(protocol=boxes.VERSION, scope=PHYSICAL, results=dict(hints), totals=dict(totals),
               segments=dict(segments), anomalies=dict(anomalies), program=sha(Path(__file__)),
               binding=sha(Path(boxes.__file__)), human_confirmation=None)
    if margins:
        obj["previous"] = HINTS
    uid = key(obj)
    store.put(uid, obj)
    valid(store.get(uid) == obj, "missing_report")
    print(uid, dict(totals), dict(segments), dict(anomalies), dict(profile))


if __name__ == "__main__":
    from argparse import ArgumentParser
    from functools import partial
    parser = ArgumentParser()
    parser.add_argument("--margins", action="store_true")
    flag = parser.parse_args().margins
    safe(lambda:protected("margin-locations" if flag else "scan-locations", False, partial(run, margins=flag)))

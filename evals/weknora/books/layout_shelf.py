"""Profile only existing revision block metadata. No OCR jobs, writes to STL or inference."""
from collections import Counter
from pathlib import Path
from time import monotonic

from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def run(check, store):
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import authorized_volume, digest
    from catalog.services.research import scan_layout as layout
    import ordered_desk as ui
    watch, budget = limited(store, check)
    items, access, _, _, preview, events, off, fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    valid(len(items) == 58 and receipt["origin"]["preview"] == preview
          and receipt["origin"]["edits"] == key(events), "wrong_inventory")
    by_book, total, programs = {}, Counter(), [sha(Path(f)) for f in (__file__, layout.__file__)]
    affected = 0
    start = monotonic()
    for n, item in enumerate(items, 1):
        watch()
        fresh()
        ed = item["edition"]
        book = authorized_volume(item, access, watch)
        valid(ui.artifact(receipt["books"][ed])["entry"]["snapshot"] == book.snapshot
              and not {ed, item["rev"], item["asset"]}.intersection(off), "released")
        snapshots = RevisionPage.objects.filter(document_revision_id=item["rev"]).order_by("page_number")
        rows, counts = {}, Counter()
        for i, snap in enumerate(snapshots.iterator(chunk_size=16), 1):
            if i % 12 == 1:
                watch()
            valid(i == snap.page_number and str(snap.pk) not in off, "wrong_page")
            counts[snap.text_source] += 1
            if snap.text_source != "ocr":
                valid(book.pages[i-1].key == str(snap.pk) and book.pages[i-1].checksum == snap.content_hash
                      and book.pages[i-1].text == snap.text, "changed_snapshot")
                continue
            row = layout.inspect(book, snap)
            valid(row["page"] not in rows, "duplicate_page")
            rows[row["page"]] = row
            counts[row["state"]] += 1
            counts["aligned_rows"] += len(row["rows"])
        watch()
        counts["pages"] = sum(counts[k] for k in ["ocr", "embedded", "none", "hybrid"])
        valid(counts["pages"] == len(book.pages) and len(rows) == counts["ocr"], "incomplete")
        fresh()
        obj = dict(programs=programs, edition=ed, snapshot=book.snapshot, stats=dict(counts), rows=rows,
                   review=None)
        stamp = key(obj)
        store.put(stamp, obj)
        valid(store.get(stamp) == obj, "lost_result")
        by_book[ed] = stamp
        total.update(counts)
        affected += int(bool(counts["columns"]))
        del obj, book, rows
        if n % 4 == 0 or n == len(items):
            budget.measure(0, "layout")
            print(n, "pages", total["pages"], "ocr", total["ocr"], "signals", total["columns"], flush=True)
    fresh()
    valid(ui.compilation(ui.latest())[0] == source and len(by_book) == len(items), "changed")
    obj = dict(protocol=layout.VERSION, programs=programs, catalog=digest(items), editions=by_book,
               counts=dict(total), affected=affected, preview=preview, changes=key(events), accepted=None)
    stamp = key(obj)
    store.put(stamp, obj)
    valid(store.get(stamp) == obj, "lost_summary")
    print(stamp, dict(total), affected, round(monotonic()-start, 2))


if __name__ == "__main__":
    safe(lambda:protected("layout-shelf", False, run))

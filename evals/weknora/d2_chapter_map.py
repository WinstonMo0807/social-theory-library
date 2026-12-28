"""Verify all prior reading intervals against authorized volumes. No inference."""
from collections import Counter

from d2_dense import locked
from d2_discourse_plan import ROOT, guarded
from d2_prefix import safe
from d2_reading_ledger import PLAN
from d2_unseen import key, freeze, shelf, valid
from d2_work import volume


def mapped(store, check, book, plan, index, report):
    from catalog.services.retrieval import chapter_map as cm
    handle, receipt = report["rows"][index-1]
    row = store.get(handle)
    valid(key(row) == receipt and handle == key([report["profile"], book.snapshot, key(plan)]),
          "changed segmentation")
    atlas = cm.intervals(book, plan, row, check)
    atlas["pointers"] = list(cm.pointers(book, atlas, check))
    return row, atlas


def pilot(atlas):
    runs = atlas["runs"]
    j = next(i for i, x in enumerate(runs) if x["kind"] == "chapter")
    left, right = runs[j:j+2]
    valid(not left["flags"] and not right["flags"] and right["kind"] == "chapter" and
          left["parent"] == right["parent"] and left["stop"] == right["first"], "unbounded section")
    return left, right


def run(check, store):
    items, access, current = shelf(check)
    report = locked(ROOT/"plan.json", PLAN)
    stats, flags, leads = Counter(), Counter(), Counter()
    rows = []
    for n, item in enumerate(items, 1):
        book, plan = volume(item, access, store, check, current)
        row, atlas = mapped(store, check, book, plan, n, report)
        current()
        handle = key(atlas)
        store.put(handle, atlas)
        rows.append(handle)
        stats.update(books=1, blank=len(atlas["blank"]), unplaced=len(atlas["unplaced"]))
        for r in atlas["runs"]:
            stats.update(intervals=1, slots=r["slots"], windows=r["stop"]-r["first"],
                         empty=len(r["empty"]), bounded_heading=int(not r["flags"]),
                         chapters=int(not r["flags"] and r["kind"] == "chapter"),
                         with_gap=int(bool(r["gaps"])))
            flags.update(r["flags"])
        leads.update(p["reason"] for p in atlas["pointers"])
        if n == 35:
            left, right = pilot(atlas)
            print("pilot", left["first"], left["stop"], left["slots"], left["gaps"],
                  Counter(p["reason"] for p in atlas["pointers"]
                          if left["start"][0] <= p["source"]["segments"][0]["page_number"]
                          < right["start"][0]), flush=True)
        if not n % 10:
            print("verified", n, flush=True)
    current()
    valid(stats["slots"] == report["totals"]["sentences"] and
          stats["windows"] == report["totals"]["windows"], "lost windows")
    output = dict(plan=PLAN, rows=rows, totals=dict(stats), flags=dict(flags), leads=dict(leads))
    print(dict(seal=freeze(ROOT/"chapter-map.json", output), **{k:output[k] for k in
               ("totals", "flags", "leads")}), flush=True)


if __name__ == "__main__":
    safe(lambda:guarded("chapter-map", run))

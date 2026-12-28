"""Run at most one foreground batch per invocation. Rebind saved replies on resume."""
import argparse
from collections import Counter

from d2_chapter_map import mapped, pilot, guarded, valid, key, ROOT, PLAN, locked, shelf, volume
from d2_discourse import Reader
from d2_discourse_plan import MODEL
from d2_prefix import safe

ATLAS = "2f97c14ae90c3545de0d00ac3cab49ae72bc2baee4dcb8939c75ba0dde272d01"


def source(check, store):
    items, access, current = shelf(check)
    book, plan = volume(items[34], access, store, check, current)
    row, atlas = mapped(store, check, book, plan, 35, locked(ROOT/"plan.json", PLAN))
    valid(key(atlas) == locked(ROOT/"chapter-map.json", ATLAS)["rows"][34], "changed map")
    left, right = pilot(atlas)
    valid(left["slots"] == 73 and not left["empty"], "changed section")
    current()
    return current, book, plan, row, atlas, left, right


def read(reader, current, book, plan, row, left):
    from catalog.services.retrieval import chapter_reading as cr
    readings = {}
    for i in range(left["first"], left["stop"]):
        current()
        handle, body, shape, _ = cr.request(book, plan, row, i, MODEL)
        answer = reader.ask("chapter-read", handle, cr.PROMPT, body, shape, current, cr.LIMIT)
        if answer is None:
            break
        result = cr.bind(book, plan, row, i, MODEL, answer)
        readings[i] = result
        print(i, result["status"], len(result["labels"]), len(result["units"]), len(result["unbound"]),
              dict(Counter(e["error"] for e in result["rejected"])), flush=True)
    current()
    return readings


def run(check, store, batches):
    current, book, plan, row, atlas, left, _ = source(check, store)
    reader = Reader(check, store, batches)
    try:
        readings = read(reader, current, book, plan, row, left)
    finally:
        reader.finish()
    current()
    summary = dict(atlas=key(atlas), results=[[i,key(v)] for i,v in readings.items()])
    print("receipts", key(summary), "remaining", left["stop"]-left["first"]-len(readings))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, choices=[0,1], default=0)
    args = parser.parse_args()
    safe(lambda:guarded("chapter-read", lambda check, store:run(check, store, args.batches)))

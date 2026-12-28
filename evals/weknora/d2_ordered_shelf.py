"""Freeze one book at a time in the private local archive. No model or production writes."""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_chapter_sequence import (BASE, MODEL, OUT, baseline, batch, fetch, freeze, guarded, key,
                                 locked, safe, sha, shelf, valid, validate, volume)
from d2_chapter_dialogue import INVENTORY, BATCH
from d2_work import desk

FOLDER = BASE / "ordered-queue-1"
PREVIOUS = "0671f8ee1cfe60f843a45612b120e9242a2833e2063b016a74ff2e1895593bf3"


def previous():
    info, spec = batch(INVENTORY, BATCH)
    validate(info)
    summary = locked(OUT / (BATCH + ".json"), PREVIOUS)
    prior, guide = baseline()
    valid(summary["scope"] == INVENTORY and summary["batch"] == BATCH and
          summary["state"] == "review_only" and len(summary["entries"]) == len(spec["entries"]),
          "previous_version")
    return info, spec, prior, guide, summary


def seed(edition, prior, guide, summary):
    early = prior["editions"].get(edition, guide["editions"][edition])["ledger"]
    return summary["visits"].get(edition, early)


def build(check, store):
    from catalog.services.retrieval import reading_queue as rq
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    desk.verify_directory(FOLDER)
    info, spec, old, guide, summary = previous()
    items, access, current = shelf(check)
    protocol = sha(Path(rq.__file__))
    index, tally, totals = {}, Counter(), Counter()
    for n, item in enumerate(items, 1):
        current()
        ed = item["edition"]
        source = info["books"][ed]
        book, plan = volume(item, access, store, check, current)
        atlas = fetch(store, source["atlas"])
        units = fetch(store, source["units"])
        origin = seed(ed, old, guide, summary)
        legacy = fetch(store, origin)
        rq.anchors(book, plan, atlas)
        valid(n == source["ordinal"] and book.source == guide["editions"][ed]["source"] and
              legacy["snapshot"] == book.snapshot and len(dict(legacy["visited"])) ==
              len(legacy["visited"]) == legacy["counts"]["visited"] and
              all(plan["parts"][i]["proof"] == proof for i, proof in legacy["visited"]), "history")
        totals.update(legacy["counts"])
        identity = key([protocol, INVENTORY, source, book.snapshot, MODEL])
        stamp = store.get(identity)
        if stamp is None:
            queue = rq.prepare(book, plan, atlas, units, MODEL, check)
            current()
            stamp = key(queue)
            store.put(stamp, queue)
            store.put(identity, stamp)
        else:
            queue = fetch(store, stamp)
        valid(queue["snapshot"] == book.snapshot and queue["atlas"] == source["atlas"] and
              queue["units"] == source["units"] and queue["model"] == MODEL and
              queue["version"] == rq.VERSION, "book_changed")
        for row in spec["entries"]:
            if row["edition"] == ed:
                stage = queue["runs"][row["index"]]
                valid(row["snapshot"] == book.snapshot and row["route"] == stage["route"] and
                      row["requests"] == [p["input"] for p in stage["packets"]], "incompatible_history")
        tally.update(queue["counts"])
        index[ed] = dict(ordinal=n, queue=stamp, legacy=origin, snapshot=book.snapshot)
        current()
        print("through", n, tally["lines"], tally["packets"], flush=True)
        sleep(.15)
    valid(totals == Counter(summary["total"]) and len(index) == len(info["books"]) and
          all(tally[k] == info["counts"][k] for k in ("windows", "slots")), "totals")
    data = dict(inventory=INVENTORY, previous=PREVIOUS, model=MODEL, protocol=protocol,
                index=index, counts=dict(tally))
    current()
    print("queue", freeze(FOLDER / "shelf.json", data), data["counts"], flush=True)


if __name__ == "__main__":
    safe(lambda: guarded("ordered-shelf", build))

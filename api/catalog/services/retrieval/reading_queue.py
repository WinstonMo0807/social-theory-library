"""Build a resumable, text-free work list from the current revision, not the search index."""
from collections import Counter

from ..academic_reading import digest, ensure
from . import chapter_sequence as sequence

VERSION = "ordered-queue-1"
cr = sequence.cr


def anchors(book, plan, atlas):
    ensure(book.snapshot == atlas["snapshot"] == plan["snapshot"] and
           book.source == plan["source"] and book.source["edition"] == atlas["edition"] and
           digest(plan) == atlas["plan"], "stale_revision")


def describe(book, plan, run, model, check):
    """Omit context-only windows. An old window may require more than one new answer."""
    rows = list(cr.lines(book, plan, run, check))
    sizes = cr.reconcile(book, plan, run, rows, check)
    blanks = [i for i, size in sizes.items() if not size]
    ensure(blanks == run["empty"], "blank_changed")
    packets = []
    for a, b in cr.packets(book, rows):
        if len(packets) % 16 == 0:
            check()
        request = cr.request(book, rows, a, b, model)
        touched = sorted({i for line in rows[a:b] for i in line.windows if sizes[i]})
        ensure(touched, "empty_packet")
        packets.append(dict(start=a, stop=b, input=request[0], windows=touched))
    observed = {i for packet in packets for i in packet["windows"]}
    ensure(observed == set(sizes) - set(blanks) and
           sum(p["stop"] - p["start"] for p in packets) == len(rows), "missing_window")
    counts = dict(lines=len(rows), packets=len(packets), windows=len(sizes), slots=sum(sizes.values()),
                  blank=len(blanks), cross_page=sum(len(r.proof["segments"]) > 1 for r in rows),
                  cross_window=sum(len(r.windows) > 1 for r in rows))
    route = digest([vars(r) for r in rows])
    return dict(route=route, packets=packets, counts=counts, sizes=list(sizes.values())), rows


def prepare(book, plan, atlas, units, model, check):
    anchors(book, plan, atlas)
    ensure(units == sequence.groups(atlas) and units[-1]["stop"] == len(plan["parts"]), "catalog")
    jobs, counts, seen = [], Counter(), set()
    for run in atlas["runs"]:
        check()
        job, _ = describe(book, plan, run, model, check)
        counts.update(job["counts"])
        jobs.append(job)
        for p in job["packets"]:
            ensure(p["input"] not in seen, "repeated_input")
            seen.add(p["input"])
    ensure(counts["windows"] == len(plan["parts"]), "incomplete")
    return dict(version=VERSION, atlas=digest(atlas), units=digest(units), snapshot=book.snapshot,
                model=model, runs=jobs, counts=dict(counts))


def reopen(book, plan, atlas, queue, index, model, check):
    anchors(book, plan, atlas)
    ensure(queue["version"] == VERSION and queue["atlas"] == digest(atlas) and
           queue["model"] == model and queue["snapshot"] == book.snapshot and
           type(index) is int and 0 <= index < len(atlas["runs"]), "stale_job")
    job, lines = describe(book, plan, atlas["runs"][index], model, check)
    ensure(job == queue["runs"][index], "changed_sentences")
    return lines

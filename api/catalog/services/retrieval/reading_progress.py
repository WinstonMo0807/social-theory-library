"""Project an authorized subset of immutable sentence answers onto old physical windows."""
from collections import Counter

from ..academic_reading import digest, ensure
from . import reading_queue as rq


def required(queue, atlas):
    """Inverted map. A packet merely supplying context never advances another window."""
    ensure(queue["version"] == rq.VERSION and queue["atlas"] == digest(atlas) and
           queue["snapshot"] == atlas["snapshot"], "stale_queue")
    depends = {}
    inputs = {}
    for j, (run, job) in enumerate(zip(atlas["runs"], queue["runs"], strict=True)):
        ensure(len(depends) == run["first"] < run["stop"] and
               sum(job["sizes"]) == run["slots"] and len(job["sizes"]) == run["stop"]-run["first"],
               "run_layout")
        for i in range(run["first"], run["stop"]):
            depends[i] = []
        cursor = 0
        for p in job["packets"]:
            k = p["input"]
            ensure(cursor == p["start"] < p["stop"] and k not in inputs and
                   p["windows"] and sorted(set(p["windows"])) == p["windows"], "duplicate_or_gap")
            inputs[k] = j
            cursor = p["stop"]
            for i in p["windows"]:
                ensure(type(i) is int and run["first"] <= i < run["stop"], "outside_run")
                depends[i].append(k)
        ensure(cursor == job["counts"]["lines"] and
               [i for i in range(run["first"], run["stop"]) if not depends[i]] == run["empty"] ==
               [i for i, n in enumerate(job["sizes"], run["first"]) if n == 0], "missing_input")
    ensure(len(depends) == queue["counts"]["windows"] and len(inputs) == queue["counts"]["packets"],
           "missing_run")
    return depends, inputs


def inspect_answer(book, job, lines, model, index, raw, expected=None):
    """Rebind before trusting or counting any recovered answer."""
    p = job["packets"][index]
    a, b = p["start"], p["stop"]
    ensure(raw and raw["input"] == p["input"], "missing_record")
    stamp = digest(raw)
    ensure(expected is None or expected == stamp, "changed_answer")
    bound = rq.cr.bind(book, lines, a, b, model, raw)
    ensure(len(bound) == b-a == len({k for k, _ in bound}), "sentence_count")
    return stamp, bound


def project(queue, atlas, history, verified):
    """History is a frozen ledger checked against the same plan. Never infer eligibility."""
    depends, inputs = required(queue, atlas)
    prior = dict(history["visited"])
    before = history["counts"]
    ensure(queue["snapshot"] == history["snapshot"] and
           len(prior) == len(history["visited"]) == before["visited"] == before["blocked"] and
           not before["eligible"] and not before["partial"] and
           all(type(i) is int and depends.get(i) for i in prior), "inconsistent_history")
    ensure(verified.keys() <= inputs.keys() and all(isinstance(s, str) and len(s) == 64
           and all(c in "0123456789abcdef" for c in s) for s in verified.values()), "unknown_answer")
    totals = Counter(books=1, eligible=0, visited=0, unread=0, blank=0, partial=0, blocked=0,
                     inherited=len(prior), touched=0, windows=0, packets=0, processed=0,
                     pending=0, sentences=0, covered=0, complete_runs=0, runs=0, repeated=0,
                     matched=0, cross_page=queue["counts"]["cross_page"])
    runs = []
    for r, job in zip(atlas["runs"], queue["runs"], strict=True):
        pending = [p for p in job["packets"] if p["input"] not in verified]
        c = Counter(windows=r["stop"]-r["first"], runs=1, blank=0, visited=0, partial=0, unread=0,
                    packets=len(job["packets"]), processed=len(job["packets"])-len(pending),
                    pending=len(pending), sentences=job["counts"]["lines"],
                    covered=job["counts"]["lines"]-sum(p["stop"]-p["start"] for p in pending))
        c["complete_runs"] = int(not pending and c["packets"] > 0)
        states = []
        for i, size in enumerate(job["sizes"], r["first"]):
            keys = depends[i]
            done = sum(k in verified for k in keys)
            if not keys:
                state = "blank"
            elif i in prior or done == len(keys):
                state = "visited"
                c.update(touched=size, blocked=1)
                if done == len(keys):
                    c.update(matched=1, repeated=int(i in prior))
            else:
                state = "partial" if done else "unread"
            c[state] += 1
            states.append(state)
        ensure(sum(c[k] for k in ("blank","visited","partial","unread")) == c["windows"],
               "count_loss")
        totals.update(c)
        runs.append(dict(counts=dict(c), states=states,
                         next_input=pending[0]["input"] if pending else None))
    ensure(totals["visited"] == totals["blocked"] ==
           totals["matched"] + len(prior) - totals["repeated"] and
           totals["processed"] == len(verified) and
           totals["touched"] >= before["touched"], "invalid_total")
    return dict(queue=digest(queue), origin=digest(history), replies=dict(verified),
                counts=dict(totals), runs=runs, state="review_only")


def pending(jobs, prior, selections, maximum):
    """An explicit ordered selection, round robin by book. No implicit scope enlargement."""
    ensure(type(maximum) is int and maximum >= 0 and selections and
           len(selections) == len(set(selections)) and set(selections) <= jobs.keys(), "scope")
    def sequence(ed):
        for r, job in enumerate(jobs[ed]["runs"]):
            for j, p in enumerate(job["packets"]):
                if p["input"] not in prior[ed]:
                    yield ed, r, j
    streams = [sequence(ed) for ed in selections]
    result = []
    while streams and len(result) < maximum:
        active = []
        for stream in streams:
            item = next(stream, None)
            if item:
                result.append(item)
                active.append(stream)
            if len(result) == maximum:
                break
        streams = active
    return result

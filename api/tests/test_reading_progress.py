from copy import deepcopy

import pytest

from catalog.services.retrieval import reading_progress as rp
from .test_academic_reading import volume, guard, digest
from .test_continuous_reading import answer, family


def source(text=None, width=780, rev="rev"):
    book = volume(text or ("他不同意。"*27 + "研究者说：“这个解释并未结束。"*7), rev=rev)
    plan, run, lines = next(family(book, width))
    run.update(kind="unassigned", parent=None, title=None, empty=[])
    atlas = dict(edition=book.source["edition"], snapshot=book.snapshot, plan=digest(plan), runs=[run])
    groups = rp.rq.sequence.groups(atlas)
    jobs = rp.rq.prepare(book, plan, atlas, groups, "m", guard)
    history = dict(snapshot=book.snapshot, visited=[],
                   counts=dict(visited=0, blocked=0, touched=0, eligible=0, partial=0))
    return book, plan, atlas, jobs, history, lines


def read(book, q, rows, packet):
    job = q["runs"][0]
    p = job["packets"][packet]
    request = rp.rq.cr.request(book, rows, p["start"], p["stop"], "m")
    return answer(request, {k:"论点" for k in request[2]["逐句"]})


def test_queue_holds_locations_not_text_or_prompts():
    book, plan, atlas, queue, history, lines = source()
    assert book.pages[0].text[:7] not in str(queue)
    assert rp.rq.reopen(book, plan, atlas, queue, 0, "m", guard) == lines
    assert all(p["input"] for p in queue["runs"][0]["packets"])


def test_checkpoint_split_window_interruption_and_idempotent_restart():
    book, plan, atlas, q, h, lines = source()
    job = q["runs"][0]
    assert len(job["packets"]) == 2 and len(plan["parts"]) == 1
    replies = {}
    before = deepcopy(h)
    for i, packet in enumerate(job["packets"]):
        a = read(book, q, lines, i)
        key, labels = rp.inspect_answer(book, job, lines, "m", i, a)
        assert len(labels) == packet["stop"] - packet["start"]
        replies[packet["input"]] = key
        report = rp.project(q, atlas, h, replies)
        c = report["counts"]
        assert c["processed"] == i+1 and c["covered"] == packet["stop"]
        assert c["visited"] == c["blocked"] == i and c["partial"] == 1-i
        assert c["unread"] == c["eligible"] == 0
        assert report == rp.project(q, atlas, h, report["replies"])
        assert report["runs"][0]["next_input"] == (job["packets"][1]["input"] if not i else None)
        if not i:
            first = report
    assert first["counts"]["partial"] == 1 and len(first["replies"]) == 1 and h == before
    assert rp.project(q, atlas, h, dict(reversed(list(replies.items())))) == report
    # Retraction invalidates the affected packet, without changing the old receipt or original.
    kept = dict(list(replies.items())[1:])
    changed = rp.project(q, atlas, h, kept)
    assert changed["counts"]["visited"] == 0 and changed["counts"]["partial"] == 1
    assert rp.project(q, atlas, h, replies) == report and h == before


def test_overlap_with_old_visits_do_not_double_count_or_skip_new_protocol():
    book, plan, atlas, q, h, lines = source()
    h["visited"].append([0, plan["parts"][0]["proof"]])
    h["counts"].update(visited=1, blocked=1, touched=q["counts"]["slots"])
    keys = [p["input"] for p in q["runs"][0]["packets"]]
    out = rp.project(q, atlas, h, {keys[0]: "e"*64})["counts"]
    assert out["visited"] == 1 and out["repeated"] == 0 and out["pending"] == 1
    out = rp.project(q, atlas, h, dict.fromkeys(keys, "b"*64))["counts"]
    assert out["repeated"] == out["visited"] == 1 and out["eligible"] == 0
    assert out["touched"] == h["counts"]["touched"]


def test_cross_window_line_and_context_do_not_credit_the_next_body():
    book, plan, atlas, q, h, lines = source("乙"*73+"。"+"没有。"*47, width=32)
    packets = q["runs"][0]["packets"]
    assert len(lines[0].windows) > 1 and len(packets) > 1
    p = packets[0]
    assert len(p["windows"]) < len(plan["parts"])
    a = read(book, q, lines, 0)
    stamp, _ = rp.inspect_answer(book, q["runs"][0], lines, "m", 0, a)
    result = rp.project(q, atlas, h, {p["input"]:stamp})
    states = result["runs"][0]["states"]
    for w in range(len(plan["parts"])):
        wanted = {i for i, row in enumerate(lines) if w in row.windows}
        answered = set(range(p["stop"]))
        assert states[w] == ("visited" if wanted <= answered else
                             "partial" if wanted & answered else "unread")


@pytest.mark.parametrize("fault", ["stale", "wrong_model", "edited", "duplicate", "holes",
                                   "outside", "unknown", "history", "blank", "order"])
def test_never_combines_missing_or_unrelated_evidence(fault):
    book, plan, atlas, q, h, lines = source()
    job = q["runs"][0]
    packet = job["packets"][0]
    with pytest.raises(ValueError):
        if fault == "stale":
            other = source(rev="new")[0]
            rp.rq.reopen(other, plan, atlas, q, 0, "m", guard)
        elif fault == "wrong_model":
            rp.rq.reopen(book, plan, atlas, q, 0, "wrong", guard)
        elif fault == "edited":
            a = read(book, q, lines, 0)
            stamp = digest(a)
            a["reply"]["1"] = "访谈"
            rp.inspect_answer(book, job, lines, "m", 0, a, stamp)
        elif fault == "unknown":
            rp.project(q, atlas, h, {"x":"b"*64})
        else:
            if fault == "duplicate":
                job["packets"][1]["input"] = packet["input"]
            elif fault == "holes":
                job["packets"].pop()
            elif fault == "outside":
                packet["windows"] = [-1]
            elif fault == "history":
                h["visited"] = [[0,"first"],[0,"second"]]
            elif fault == "blank":
                job["sizes"][0] = 0
            elif fault == "order":
                packet["start"] = 1
            rp.project(q, atlas, h, {})


def test_reordered_queue_never_uses_a_different_book_and_no_context_widening():
    q1 = source()[3]
    q2 = source(rev="other")[3]
    jobs, seen = dict(a=q1, b=q2), dict(a={}, b={})
    assert rp.pending(jobs,seen,["b","a"],3) == [("b",0,0), ("a",0,0), ("b",0,1)]
    seen["a"][q1["runs"][0]["packets"][0]["input"]] = "b"*64
    assert rp.pending(jobs,seen,["a"],32) == [("a",0,1)]
    assert rp.pending(jobs,seen,["a"],0) == []
    for wrong in ([], ["c"], ["a","a"]):
        with pytest.raises(ValueError):
            rp.pending(jobs, seen, wrong, 1)

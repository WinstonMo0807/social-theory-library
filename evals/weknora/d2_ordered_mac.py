"""Read the existing Mac catalog from an independent bundle in read-only mode."""
from collections import Counter
import json
import os
from pathlib import Path
from time import monotonic, sleep, time_ns
import traceback
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
from pressure_guard import TrialGuard


def verify(guard, base, root, checkpoint):
    from readonly import g
    import chapter_catalog as catalog
    import compilation_status as panel
    import ordered_desk as resume
    import research_desk as desk
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog.services.academic_reading import ensure, digest

    ensure(root.name == "Resources" and root.parent.parent.suffix == ".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in
        (catalog, panel, resume, desk, resume.rp, resume.rp.rq)), "dev_import")
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0] == "on", "read_only")

    def check():
        guard.check()
        if panel.request(base) != "release":
            raise InterruptedError

    check()
    health = panel.status(base)["reports"]["ordered"]
    log, source, summary = resume.latest()
    ensure(checkpoint == log["checkpoint"] and health["state"] == log["state"] and
           health["counts"] == log["counts"], "dashboard")
    active = get_user_model().objects.filter(is_active=True)
    admin = active.get(username="stl-test-admin")
    reader = active.get(username="stl-test-reader")
    raw = dict(op="researchDesk", discourse=True, section="atlas", query="", gaps=False, routes=False)
    with patch.object(catalog, "authorized_volume", side_effect=AssertionError):
        data = desk.serve(admin, dict(raw, editions=[]))
        ids = [p["id"] for p in data["shelf"]]
        ensure(not data["blocks"] and set(ids) == source["index"].keys() and len(ids)==58, "empty")
    stats, times = Counter(), []
    real = catalog.authorized_volume

    def deny(editions, actor=admin, **kw):
        check()
        try:
            desk.serve(actor, dict(raw, editions=editions, **kw))
        except (ValueError,PermissionError):
            stats.update(rejected=1)
        else:
            raise ValueError("wrongly_accepted")

    first = ids[:1]
    deny(first, reader)
    deny(first*2)
    deny(ids[:3])
    deny(first, confirm=True)
    deny(first, query="x"*501)
    deny(first, force=True)
    with patch.object(resume, "SHELF", "0"*64):
        deny(first)
    with patch.object(resume, "last", return_value=dict(log, counts={})):
        deny(first)
    with patch.object(resume, "last", return_value=dict(log, state="paused")):
        ensure("暂停" in resume.notice(resume.latest()), "paused")
    original = catalog.allowed
    manifest = catalog.read("discourse-1/chapter-catalog.json", catalog.MANIFEST)["editions"]
    permitted = original(admin,manifest,first)
    with patch.object(catalog, "allowed", side_effect=[permitted, (permitted[0], {})]):
        deny(first)
    with patch.object(catalog, "current_operator", side_effect=[admin, reader]):
        deny(first)

    def request(eds, *, count=True):
        check()
        books = {}
        def selected(item,*args):
            ed = item["edition"]
            ensure(ed in eds and ed not in books, "outside_selection")
            books[ed] = real(item,*args)
            return books[ed]
        begin = monotonic()
        with patch.object(catalog, "authorized_volume", side_effect=selected):
            answer = desk.serve(admin, dict(raw, editions=eds))
        milliseconds = round((monotonic()-begin)*1000)
        check()
        ensure(set(eds) == books.keys() and answer["stamp"] == checkpoint and not answer["hits"],
               "changed_scope")
        if not count:
            return milliseconds, {v["id"] for v in answer["blocks"]}
        times.append(milliseconds)
        ed, = eds
        book = books[ed]
        plan = book.plan(guard.check,780)
        paper = resume.artifact(summary["books"][ed])
        queue = resume.artifact(paper["queue"])
        atlas = resume.artifact(queue["atlas"])
        unique = set()
        for block, run, row, scheduled in zip(answer["blocks"], atlas["runs"],
                                               paper["runs"], queue["runs"], strict=True):
            ensure(block["id"] not in unique and "均待核" in block["text"], "duplicate")
            unique.add(block["id"])
            c = row["counts"]
            ensure(f"已遍历 {c['visited']}，部分遍历 {c['partial']}" in block["text"] and
                   f"{c['covered']} / {c['sentences']}" in block["text"], "progress")
            parts = block["proofs"]
            ensure(parts[0]["role"] == "回原页" and len({x["key"] for x in parts}) == len(parts),
                   "proof_ids")
            for proof in parts:
                uri = urlsplit(proof["url"])
                n = proof["page"]
                ensure(proof["edition"] == ed and uri.scheme == "https" and uri.hostname == "books.winstonmo.com"
                       and uri.path == "/reader/" + book.source["asset"] and
                       parse_qs(uri.query) == dict(page=[str(n)],revision=[book.source["rev"]]), "link")
                page = book.pages[n-1]
                if "start" in proof:
                    a, b = proof["start"], proof["end"]
                    ensure(0 <= a < b <= len(page.text) and page.text[a:b] == proof["exact"], "interval")
                else:
                    ensure(proof["exact"] in page.text, "heading")
                stats.update(links=1)
            # Compare the UI against the first unanswered model input on freshly split physical pages.
            lines = list(resume.rp.rq.cr.lines(book, plan, run, lambda: None))
            packets = list(resume.rp.rq.cr.packets(book, lines))
            expected = []
            cursor = 0
            for (a,b), p in zip(packets, scheduled["packets"], strict=True):
                if p["input"] not in paper["replies"]:
                    expected = book.verify(lines[a].proof)
                    break
                cursor = b
            shown = [v["exact"] for v in parts if v["role"] == "下一处待顺读"]
            last = [v["exact"] for v in parts if v["role"].startswith("已读至此")]
            ensure(shown == expected and last == (book.verify(lines[cursor-1].proof) if cursor else []),
                   "wrong_boundary")
            stats.update(next=int(bool(expected)), last=int(bool(last)), sections=1)
            if not stats["sections"] % 10:
                check()
        return unique

    sample = set()
    for i, ed in enumerate(ids, 1):
        blocks = request([ed])
        if i <= 2:
            sample.update(blocks)
        stats.update(books=1)
        if i % 4 == 0:
            print("through", i, stats["sections"], stats["links"], flush=True)
        sleep(.12)
    pair_ms, union = request(ids[:2], count=False)
    check()
    ensure(union == sample and stats["sections"] == summary["counts"]["runs"] and
           resume.latest()[0] == log, "incomplete")
    times.sort()
    n = len(times)
    result = dict(checkpoint=checkpoint, stats=dict(stats), p50=times[(n-1)//2],
                  p95=times[(95*n-1)//100], maximum=times[-1], pair=pair_ms)
    with (base/("ordered-mac-" + str(time_ns()) + ".json")).open("x") as f:
        json.dump(result, f)
        print(Path(f.name).name, result, flush=True)


if __name__ == "__main__":
    base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base, "ordered-mac") as monitor:
            verify(monitor,base,Path(os.environ["ST"]).resolve(),os.environ["CHECKPOINT"])
    except Exception as exc:
        print(type(exc).__name__, [(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

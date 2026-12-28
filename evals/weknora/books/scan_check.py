"""Serial Mac page checks for the flagged OCR evidence. Use the existing Vision helper in memory."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
from time import monotonic

from books.knowledge import reopen
from books.verify_boxes import HINTS, PHYSICAL
from books.verify_physical import verified, render
from contexts.session import protected, safe
from d2_discourse_plan import valid, key, sha
from d2_ordered_units import BASE, desk
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from pressure_guard import mac_level

SOURCE = "3a9444704f8337e038ca02542013068e516433e39babb6a8ad522e7c76aea00b"


def recognize(exe, stamp, file, fingerprint, page, check, current):
    from d2_voice_cycle import resident
    from resource_cycle import inactive
    current()
    valid(sha(exe) == stamp, "changed_binary")
    if not inactive() or resident(check) or mac_level() != 1:
        raise InterruptedError("not_idle")
    check()
    begin = monotonic()
    proc = subprocess.Popen([str(exe), str(file), fingerprint, str(page)], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    peak = 0
    try:
        while True:
            check()
            try:
                result, _ = proc.communicate(timeout=.35)
                break
            except subprocess.TimeoutExpired:
                if monotonic()-begin > 90:
                    raise TimeoutError("vision_timeout")
                read = subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(proc.pid)],
                                      capture_output=True, timeout=2)
                if read.returncode == 0 and read.stdout.strip().isdigit():
                    peak = max(peak, int(read.stdout))
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
    check()
    valid(proc.returncode == 0 and 0 < len(result) < 2**22, "vision_error")
    return json.loads(result), dict(ms=round((monotonic()-begin)*1000), sampled_rss_kib=peak or None)


def run(check, store, args):
    import fitz
    import ordered_desk as ui
    from catalog.models import Asset, RevisionPage
    from catalog.services.research import book_review, image_crosscheck as proof
    watch, budget = limited(store, check)
    path = BASE/args.directory
    desk.verify_directory(path)
    exe = path/"recognize"
    src = Path("inference_service/native/recognize_review_pages.swift")
    valid(path.resolve().parent == BASE.resolve() and path.name.startswith("scan-tool-")
          and not exe.is_symlink() and exe.is_file() and sha(src) == SOURCE
          and sha(exe) == args.sha256, "invalid_native_tool")
    items, access, _, _, preview, events, off, fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/book_review.STATUS)
    visible = book_review.active(source, head, ui.artifact(head["checkpoint"]))
    table, hints = ui.artifact(PHYSICAL), ui.artifact(HINTS)
    gaps = ui.artifact(table["scope"])
    valid(gaps["source"] == source["checkpoint"] and gaps["knowledge"] == head["checkpoint"]
          and hints["scope"] == PHYSICAL and receipt["origin"]["preview"] == preview
          and receipt["origin"]["edits"] == key(events) and table["fitz"] == fitz.VersionBind
          and len(items) == 58, "different_stage")

    def current():
        fresh()
        valid(ui.compilation(ui.latest())[0] == source and desk.last(BASE/book_review.STATUS) == head,
              "new_progress")

    targets = defaultdict(lambda:defaultdict(set))
    for mid, pos in gaps["positions"].items():
        if pos[2] == "anomaly":
            valid(mid not in off and pos[1] not in off, "withdrawn")
            for row in hints["results"][mid].values():
                valid(row["source"] == "ocr" and row["page_id"] not in off, "unavailable")
                targets[pos[0]][row["page_id"]].update(b["id"] for b in row["blocks"])
    valid(0 < sum(map(len, targets.values())) <= 4, "batch_limit")
    program = dict(binding=sha(Path(proof.__file__)), cli=sha(Path(__file__)), native=SOURCE,
                   binary=args.sha256, system=platform.mac_ver()[0])
    summaries, counts, flagged = {}, Counter(), Counter()
    calls = 0
    for n, item in reversed(list(enumerate(items, 1))):
        ed = item["edition"]
        if ed not in targets:
            continue
        current()
        book, records, _, _ = reopen(item, access, ui.artifact(receipt["books"][ed]), watch)
        valid(all(e["unit"]["id"] in visible for r in records for e in r["entries"]), "withdrawn_draft")
        ids = table["files"][ed]
        valid(ids[0] == book.snapshot and ids[1] == item["asset"] and not set(ids[1:3]).intersection(off),
              "moved_file")
        asset = Asset.objects.get(pk=ids[2], edition_id=ed, kind=Asset.Kind.ORIGINAL)
        file, original = verified(asset, book, watch)
        with fitz.open(str(file)) as pdf:
            for pid in sorted(targets[ed], key=lambda k:table["pages"][k]["physical"]):
                current()
                old = table["pages"][pid]
                k = old["physical"]
                page = pdf[k-1]
                snap = RevisionPage.objects.get(pk=pid, document_revision_id=item["rev"])
                valid(old["render"] == render(page, watch) and file.stat() == original
                      and str(snap.pk) == book.pages[k-1].key and page.rotation == 0
                      and page.cropbox == page.mediabox == page.rect and page.first_annot is None
                      and page.first_widget is None, "moved_page")
                blocks = targets[ed][pid]
                tag = key([program, book.snapshot, pid, old, snap.blocks, snap.geometry])

                def observe():
                    nonlocal calls
                    if args.verify:
                        raise ValueError("missing_observation")
                    reply, usage = recognize(exe, args.sha256, file, asset.sha256, k, watch, current)
                    calls += 1
                    result = proof.compare(book, snap, page, reply)
                    valid(file.stat() == original, "file_changed")
                    return dict(program=program, result=result, usage=usage)

                data = store.step("scan-page", tag, observe, current)
                row = data["result"]
                valid(data["program"] == program and row["page"] == pid and row["snapshot"] == book.snapshot
                      and row["content"] == snap.content_hash and row["layout"] == proof.digest([snap.blocks, snap.geometry])
                      and set(row["states"]) == {b["id"] for b in snap.blocks}
                      and blocks <= row["states"].keys() and not row["approved"], "stale")
                subset = Counter(row["states"][b] for b in blocks)
                counts.update(row["states"].values())
                flagged.update(subset)
                summaries[pid] = [tag, key(data)]
                print(n, k, row["observations"], row["unmatched"], dict(subset), data["usage"], flush=True)
                budget.measure(calls, "scan")
        current()
        valid(file.stat() == original, "file_changed")
        del book, records
    current()
    valid(set(summaries) == {pid for rows in targets.values() for pid in rows}, "missing")
    obj = dict(scope=HINTS, pages=summaries, counts=dict(counts), flagged=dict(flagged), program=program,
               academic_acceptance=None)
    uid = key(obj)
    store.put(uid, obj)
    valid(store.get(uid) == obj, "missing_summary")
    print(uid, dict(counts), dict(flagged), "calls", calls)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("directory")
    parser.add_argument("sha256")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    safe(lambda:protected("scan-check", not args.verify, lambda check, store:run(check, store, args)))

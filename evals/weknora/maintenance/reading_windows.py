"""Local mechanical control. Join the ordered shelf to the accepted edition plans, one book at a time."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import time
from unittest.mock import patch

from contexts import preflight, session
from contexts.batch_guard import BatchGuard
from d2_ordered_read import FOLDER, INVENTORY, MODEL, SHELF, desk, fetch, key, locked, sha, shelf, volume
from maintenance.edition_controls import require
from scholar.edition_trial import StrictProbe


def summarize(index, lines, check):
    counts = Counter()
    for i, line in enumerate(lines):
        if i % 64 == 0:
            check()
        proof = line.proof
        cover = index.cover(proof)
        pieces = cover.parts
        book = index.book
        # Check the clipped partition against the original segment coordinates.
        restored = []
        j = 0
        for segment in proof["segments"]:
            n, cursor = segment["page_number"], segment["start"]
            page = book.pages[n-1]
            slices = []
            while j < len(pieces) and pieces[j][0] == n:
                _, start, end, _ = pieces[j]
                require(cursor == start < end <= segment["end"], "discontinuous_window")
                slices.append(page.text[start:end])
                cursor = end
                j += 1
            require(cursor == segment["end"], "incomplete_position")
            restored.append("".join(slices))
        require(j == len(pieces) and restored == book.verify(proof), "wrong_original")
        count = len(cover.windows)
        cross = len(restored) > 1
        gap = bool(cover.restored)
        counts.update(lines=1, characters=sum(map(len,restored)), restored=cover.restored,
                      cross=int(cross), spacing=int(gap), many=int(count>1),
                      multiple_pages_and_spacing=int(cross and gap))
        counts["width_"+str(min(5,count))] += 1
        counts["position_"+("across" if cross else "one_page")+("_gap" if gap else "_exact")+
               ("_multi" if count>1 else "_one")] += 1
        alone = count == 1 and not gap
        counts["contained" if alone else "return_to_page"] += 1
        for name, flag in (("quotation", any(f in line.flags for f in
                ("quoted_before","quote_continues","nested","unmatched_close"))),
                ("open_end", "open_right" in line.flags), ("signal", bool(line.signals))):
            if flag:
                counts[name] += 1
                counts[name+"_return"] += int(not alone)
    return counts


def validate(row, stamp, count, windows):
    data = row["counts"]
    require(row["seal"] == stamp and row["windows"] == windows
            and all(type(v) is int and v >= 0 for v in data.values())
            and data["lines"] == count == data["contained"] + data["return_to_page"]
            and sum(v for k,v in data.items() if k.startswith("position_")) == count
            and sum(v for k,v in data.items() if k.startswith("width_")) == count
            and data["contained"] == data.get("position_one_page_exact_one",0)
            and data["cross"] <= data["return_to_page"] and data["spacing"] <= data["return_to_page"]
            and data["restored"] <= data["characters"], "invalid_totals")


def run(check, store, limit):
    from django.db import connection
    from django.contrib.auth import get_user_model
    from readonly import g
    from catalog.services import academic_reading
    from catalog.services.retrieval import reading_queue as rq, sentence_windows as sw, edition_bundle
    from catalog.services.retrieval.academic_exact import live_scope
    from d2_shelf_checks import bp
    from books.shelf_session import scheduled_pause

    def signature():
        return key([SHELF, bp.MANIFEST, *(sha(Path(p)) for p in
            (__file__, sw.__file__, rq.__file__, rq.cr.__file__, academic_reading.__file__))])
    code = signature()
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        require(cursor.fetchone()==("on",), "not_readonly")
    desk.verify_directory(FOLDER)
    manifest = locked(FOLDER/"shelf.json", SHELF)
    docs = store.get(bp.MANIFEST)
    require(manifest["inventory"] == INVENTORY and manifest["model"] == MODEL
            and manifest["protocol"] == sha(Path(rq.__file__)) and key(docs)==bp.MANIFEST
            and docs["scope"] == bp.SHA and docs["code"] == [sha(Path(p)) for p in
            (bp.plans.__file__,edition_bundle.__file__)], "different_plan")
    items, access, refresh = shelf(check)
    require(len(items)==58 and {x["edition"] for x in items} == docs["books"].keys() ==
            manifest["index"].keys(), "different_shelf")
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)

    def current():
        refresh()
        if scheduled_pause() or not preflight.continuity():
            raise InterruptedError("continuity")
        user.refresh_from_db(fields=["is_active"])
        actor, statuses, books = live_scope(user, list(docs["books"]))
        expected = {v["edition"]:v for v in items}
        require(user.is_active and actor==str(user.pk) and set(access)==set(statuses)
                and len(books)==58 and all(v.items() <= expected[v["edition"]].items() for v in books),
                "scope_changed")

    def count(item, idx, header):
        book, plan = volume(item, access, store, check, current)
        queue = fetch(store, idx["queue"])
        atlas = fetch(store, queue["atlas"])
        rq.anchors(book, plan, atlas)
        require(book.snapshot == idx["snapshot"] == queue["snapshot"] and
                queue["model"] == MODEL and queue["version"] == rq.VERSION, "stale_lines")
        ptr = docs["books"][item["edition"]]
        projection = store.get(ptr["key"])
        require(key(projection) == ptr["body"] and projection["info"] == header, "stale_index")
        index = sw.SentenceWindows(book, projection, check)
        result = Counter()
        for run, expected in zip(atlas["runs"],queue["runs"],strict=True):
            check()
            lines = list(rq.cr.lines(book,plan,run,check))
            require(academic_reading.digest([vars(r) for r in lines]) == expected["route"] and
                    len(lines) == expected["counts"]["lines"], "changed_sentence")
            result.update(summarize(index, lines, check))
        require(result["lines"] == queue["counts"]["lines"] and
                result["cross"] == queue["counts"]["cross_page"], "count_mismatch")
        return result

    current()
    results, total = [], Counter()
    fresh = windows = 0
    for number, item in enumerate(items, 1):
        current()
        idx = manifest["index"][item["edition"]]
        header = bp.plans.snapshot(g,item)
        require(idx["ordinal"]==number and item["kw"]==header["expected"], "edition_order")
        stamp = key(["reading-windows-1",code,idx,header])
        row = store.get(stamp)
        if row is None:
            if fresh >= limit:
                break
            counts = count(item,idx,header)
            counts.setdefault("contained",0)
            counts.setdefault("return_to_page",0)
            row = dict(seal=stamp,counts=dict(counts),windows=header["expected"])
            fresh += 1
        expected = fetch(store,idx["queue"])["counts"]["lines"]
        validate(row,stamp,expected,header["expected"])
        current()
        require(header==bp.plans.snapshot(g,item) and signature()==code, "changed_inputs")
        store.put(stamp,row)
        require(store.get(stamp)==row, "missing_book_receipt")
        results.append(key(row))
        total.update(row["counts"])
        windows += row["windows"]
        if number%4==0 or number==58:
            print("through",number,total["lines"],total["return_to_page"],flush=True)
            time.sleep(.5)
    current()
    if len(results) < 58:
        print("partial",len(results),fresh,total["lines"],flush=True)
        return
    require(total["lines"]==351208 and total["cross"]==18822 and windows==150562,
            "incomplete_shelf")
    report=dict(protocol=code,books=results,counts=dict(total),windows=windows,
                judgments=None,model_calls=0)
    stamp = key(report)
    store.put(stamp,report)
    require(store.get(stamp)==report, "missing_receipt")
    print("sentence-coverage",stamp,windows,fresh,dict(total),flush=True)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--limit",type=int,choices=range(59),default=4)
    args = cli.parse_args()
    preflight.main(False)
    with patch.multiple(session, Probe=StrictProbe, TrialGuard=BatchGuard):
        session.safe(lambda:session.protected("reading-windows",False,
                                             lambda check,store:run(check,store,args.limit)))

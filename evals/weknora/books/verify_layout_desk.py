"""Exercise local authenticated IPC handlers. This test does not launch a window or publish data."""
from collections import Counter
from pathlib import Path
from time import monotonic


def exercise(check, report_key, *, all_books=True):
    import book_review_desk as review
    import research_desk as ui
    from context_desk import artifact
    from catalog.services.academic_reading import digest
    from catalog.services.academic_wiki import page_link
    from catalog.services.research import scan_queue as queue
    from catalog.models import RevisionPage
    from django.contrib.auth import get_user_model
    from d2_desk_decode import decode
    from chapter_catalog import allowed, current_operator, MANIFEST
    from blind_review import read

    actors = get_user_model().objects.filter(is_active=True)
    admin = actors.get(username="stl-test-admin")
    reader = actors.get(username="stl-test-reader")
    snapshot = review.latest()
    head, receipt = review.compilation(snapshot)
    report = artifact(report_key)
    assert head["checkpoint"] == report["source"] and report["index"] == queue.INDEX
    assert review.last(review.BASE/review.book_review.STATUS)["checkpoint"] == report["knowledge"]
    index = artifact(queue.INDEX)
    manifest = read("discourse-1/chapter-catalog.json", MANIFEST)["editions"]
    access, books = allowed(current_operator(admin), manifest, list(index["editions"]))
    assert books.keys() == index["editions"].keys()
    req = dict(op="researchDesk", discourse=True, view="sequence", section="continuous", mode="book_review")
    stats, ids, latencies, signatures = Counter(), {}, [], {}
    repeats = artifact("5c1ef4904fbd4e5d2bbbee31cf11b708a2b236d37ce6bc15d04b54f968529901")
    assert repeats["scope"] == report["source"]
    import repeat_desk
    recoverable = {digest([repeat_desk.VERSION, r]):r for r in repeats["reviewed"].values()}

    def get(focus, editions, query="", **extra):
        check()
        start = monotonic()
        result = ui.serve(admin, dict(req, editions=editions, focus=focus, query=query, **extra))
        latencies.append(round((monotonic()-start)*1000))
        decode(result)
        stats["responses"] += 1
        assert {it["id"] for it in result["shelf"]} == books.keys()
        assert all(p["edition"] in editions for b in result["blocks"] for p in b["proofs"])
        return result

    def reject(user, focus, editions, **args):
        check()
        try:
            ui.serve(user, dict(req, editions=editions, focus=focus, query="", **args))
        except (ValueError, PermissionError) as exc:
            assert str(exc) != "held"
            stats["denials"] += 1
            return
        raise AssertionError("wrong_scope")

    assert not get("scan", [])["blocks"] and not get("columns", [])["blocks"]
    cursor_tested = False
    shown, nearby, per_book = set(), set(), {}
    for i, (ed, item) in enumerate(books.items()):
        if not all_books and ed not in report["by_edition"]:
            continue
        source = artifact(receipt["books"][ed])
        proof = artifact(index["editions"][ed])
        ids[source["ordinal"]] = ed
        packets = []
        view = review.reopen(item, access, source, snapshot[1]["index"][ed], report["withheld"]["units"].keys()
                             | set(report["holds"]), check, packets)
        expected = {p["id"]:p for r in packets for p in r["context"]
                    if p["id"] in report["by_edition"].get(ed, [])}
        repeats_page = get("repeats", [ed])
        proposed = list(repeats_page["blocks"])
        while repeats_page["cursor"]:
            c = repeats_page["cursor"]
            assert len(proposed) <= len(recoverable)
            repeats_page = get("repeats", [ed], cursor=[c["ordinal"], c["edition"], c["stamp"]])
            proposed.extend(repeats_page["blocks"])
        for card in proposed:
            row = recoverable.pop(card["id"])
            assert row["status"] == "held_for_review" and "尚未编入工作稿" in card["text"]
            assert not row["retrieval_eligible"] and not row["publication_eligible"]
            stats.update(repaired=1, exact_selections=len(row["evidence"]), omitted=len(row["edits"]))
            assert len(card["proofs"]) >= len(row["evidence"])
            for p in card["proofs"]:
                assert p["exact"] == view.book.pages[p["page"]-1].text[p["start"]:p["end"]]
                assert p["url"] == page_link(dict(asset=item["asset"],rev=item["rev"],
                                                  segments=[dict(page_number=p["page"])]))
        actual = get("scan", [ed])
        cards = actual["blocks"]
        while actual["cursor"]:
            c = actual["cursor"]
            assert len(cards) <= len(expected)
            actual = get("scan", [ed], cursor=[c["ordinal"], c["edition"], c["stamp"]])
            cards.extend(actual["blocks"])
        assert len(cards) == len(expected)
        for block in cards:
            matches = [(mid, ref) for mid, ref in expected.items() if
                       [(p["page"], p["start"], p["end"]) for p in block["proofs"]] ==
                       [(s["page_number"], s["start"], s["end"]) for s in ref["segments"]]]
            (mid, ref), = matches
            expected.pop(mid)
            assert [p["exact"] for p in block["proofs"]] == view.book.verify(ref)
            assert [p["url"] for p in block["proofs"]] == [
                page_link(dict(ref, segments=[s])) for s in ref["segments"]]
            texts = {e["unit"]["id"]: e["unit"]["statement"] for r in packets for e in r["entries"]
                     if any(sel["parent"]["id"] == mid for sel in e["selected"])}
            assert all(t in block["text"] for t in texts.values())
            if "contexts" in report:
                related = report["contexts"][mid]
                assert set(related["direct"]) == texts.keys()
                assert f"直接选用 {len(texts)} 份" in block["kind"]
                assert f'仅作语境 {len(related["context"])} 份' in block["kind"]
                for uid in related["context"]:
                    assert view.entries[uid]["unit"]["statement"] in block["text"]
                if related["context"] and not nearby:
                    word = view.entries[related["context"][0]]["unit"]["statement"][:160]
                    assert block in get("scan", [ed], word)["blocks"]
                shown.update(texts)
                nearby.update(related["context"])
                stats["context_rows"] += len(related["context"])
            stats.update(cases=1, positions=len(block["proofs"]), explanations=len(texts),
                         visual=int("两次识别" in block["text"]))
        assert not expected
        if cards:
            page = str(cards[0]["proofs"][0]["page"])
            assert cards[0] in get("scan", [ed], page)["blocks"]
        result = get("columns", [ed])
        wanted = sorted([r for r in proof["rows"].values() if r["state"] != "no_signal"
                         and view.book.pages[r["number"]-1].text.strip()], key=lambda r:r["number"])
        first = list(result["blocks"])
        if result["cursor"] and not cursor_tested:
            c = result["cursor"]
            cursor = [c["ordinal"], c["edition"], c["stamp"]]
            reject(admin, "scan", [ed], cursor=cursor)
            reject(admin, "columns", [ed], cursor=[c["ordinal"]+1, ed, c["stamp"]])
            first.extend(get("columns", [ed], cursor=cursor)["blocks"])
            cursor_tested = True
        assert len(first) == min(len(wanted), 12 if len(first) > 6 else 6)
        for row, block in zip(wanted, first):
            n = row["number"]
            assert block["id"] == digest([queue.VERSION, queue.INDEX, row["page"]])
            assert len(block["proofs"]) == (len(row["rows"][0]) if row["rows"] else 1)
            if row["rows"]:
                assert [[p["start"], p["end"]] for p in block["proofs"]] == row["rows"][0]
            for p in block["proofs"]:
                assert p["page"] == n and p["exact"] == view.book.pages[n-1].text[p["start"]:p["end"]]
                assert p["url"] == page_link(dict(asset=item["asset"], rev=item["rev"], segments=[dict(page_number=n)]))
            stats.update(pages=1, blocks=len(block["proofs"]))
        signatures[ed] = digest([cards, first, proposed])
        per_book[ed] = [digest(b) for b in cards]
        stats["editions"] += 1
        if stats["editions"] % 8 == 0:
            print("checked", stats["editions"], flush=True)
        del view, packets
    if "contexts" in report:
        assert set(report["holds"]) == shown
        assert report["counts"]["context_only"] == len(nearby-shown)
        assert not (shown | nearby) & report["disputed"]["units"].keys()
        stats["other_drafts"] = len(nearby-shown)
    if 4 in ids and 35 in ids:
        pair = [ids[35], ids[4]]
        pair_cards, cursor = [], None
        for _ in range(stats["cases"]+1):
            data = get("scan", pair, **({"cursor":cursor} if cursor else {}))
            pair_cards.extend(digest(b) for b in data["blocks"])
            stats["paired_batches"] += 1
            c = data["cursor"]
            if not c:
                break
            cursor = [c["ordinal"], c["edition"], c["stamp"]]
        else:
            raise AssertionError("cursor_loop")
        assert pair_cards == [stamp for ed in sorted(pair) for stamp in per_book[ed]]
        assert not recoverable
        for focus in ("columns","scan","repeats"):
            reject(reader, focus, pair)
            reject(admin, focus, pair+[ids[2]])
            reject(admin, focus, [pair[0],pair[0]])
            reject(admin, focus, ["invalid"])
    check()
    assert review.compilation(review.latest())[0] == head
    latencies.sort()
    print(dict(stats), "p50", latencies[(len(latencies)-1)//2],
          "p95", latencies[(len(latencies)*95-1)//100], "signature", digest(signatures), flush=True)
    return stats

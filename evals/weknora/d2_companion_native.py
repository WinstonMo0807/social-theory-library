"""Read back the current notebook and adopted corrections through the isolated Standard API.

The client never changes a book. Keep text and session material out of the receipts.
Only request pages covering the selected intervals. Check every returned row.
"""
from collections import Counter
from pathlib import Path
import time

from d2_bound_service import BASE, ROOT, FOLDER, NAME, read, check, run, log, freeze, sha, safe, binding
from d2_shelf_links import PIN, get, meter, confinement, online, bp, verify_window
from d2_companion import CATALOGUE, load_routes

WIDTH = 96


def cut(book, proofs, documents, contents, generation, positions=None):
    """Account for every character. Only supply genuine whitespace gaps from RevisionPage."""
    from catalog.services.retrieval.excerpt_readback import from_windows
    hits = from_windows(book, proofs, documents, generation=generation)
    counts = Counter()
    for proof in proofs:
        uid = proof["id"]
        check(uid in hits, "nonspace_missing")
        hit = hits[uid]
        coverage = hit["coverage"]
        if positions is not None:
            expected = positions[uid]
            check(set(expected["windows"]) == coverage["dependencies"].keys()
                  and expected["whole"] == coverage["whole"]
                  and expected["spaces"] == len(hit["source_spaces"]), "route_drift")
        counts.update([coverage["state"]])
        counts.update(positions=1, split_pages=int(len({s["page_number"] for s in proof["segments"]}) > 1))
        for seg, row, text in zip(proof["segments"], coverage["ranges"], hit["segments"], strict=True):
            start = seg["start"]
            cells = [None] * len(text)
            for a, b, key in row["pieces"]:
                span, = documents[key]["segments"]
                offset = span["start"]
                part = contents[key][a-offset:b-offset]
                check(span["page_number"] == seg["page_number"] and len(part) == b-a
                      and part == text[a-start:b-start], "wrong_fragment")
                cells[a-start:b-start] = part
            for a, b in row["gaps"]:
                value = text[a-start:b-start]
                check(value.isspace() and all(x is None for x in cells[a-start:b-start]), "gap")
                cells[a-start:b-start] = value
                counts.update(gaps=1, spaces=b-a)
            check(None not in cells and "".join(cells) == text, "unread")
            counts.update(segments=1, characters=len(text))
    return counts


def select(windows, positions, pages):
    result = {key for row in positions.values() for key in row["windows"]}
    result.update(key for key, n, *_ in windows if n in pages)
    indices = {i for i, row in enumerate(windows) if row[0] in result}
    check(len(indices) == len(result), "lost_window")
    return indices


def anchor_address(header, row):
    """Standard hashes a raw string. An STL anchor hashes an ordered list, even for one span."""
    from catalog.services.academic_reading import digest
    evidence = row["metadata"]["Evidence"]
    seg, = evidence["Segments"]
    body = row["content"]
    check(digest(body) == row["content_hash"] == evidence["Checksum"] == seg["Checksum"]
          and len(body) == seg["End"] - seg["Start"], "invalid_segment")
    return dict(anchor=evidence["Anchor"], edition=header["Edition"], asset=header["Asset"],
                revision=header["Revision"], checksum=digest([body]),
                segments=[dict(page_number=seg["Page"], start=seg["Start"],
                               end=seg["End"], content_hash=seg["Checksum"])])


def read_selected(c, doc, header, kb, book, windows, indices, current):
    offsets, cursor = [], 0
    for page in book.pages:
        offsets.append(cursor)
        cursor += len(page.text) + 1
    refs, contents = {}, {}
    batches = sorted({i//WIDTH + 1 for i in indices})
    for i, page in enumerate(batches):
        if i and not i % 8:
            current()
        reply = get(c, "chunks/"+doc, page=page, page_size=WIDTH)
        rows = reply["data"]
        left = (page-1)*WIDTH
        check(reply["total"] == len(windows) and reply["page"] == page and
              [r["chunk_index"] for r in rows] == list(range(left, min(left+WIDTH, len(windows)))),
              "order_or_total")
        for row in rows:
            verify_window(row, header, kb, doc, book, windows, offsets)
            if row["chunk_index"] not in indices:
                continue
            key = row["metadata"]["Evidence"]["Window"]
            check(key not in refs, "repeated")
            refs[key] = anchor_address(header, row)
            contents[key] = row["content"]
        time.sleep(.035)
    check(len(contents) == len(indices), "missing")
    return refs, contents, len(batches)


def review(c, config, store, it, approval, pointer, part, staff, current):
    from readonly import g
    from catalog.models import PageTextRevision
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval import correction_history as history
    from catalog.services.retrieval.compiled_evidence import identity
    current()
    plan = store.get(pointer["key"])
    info = plan["info"]
    src = info["source"]
    target = approval["binding"]
    check(identity(plan) == pointer["body"] and plan["source_complete"] and
          approval["document"] == info["document"] and approval["access"] == it["access"]
          and all(it[k] == v for k, v in src.items()), "edition")
    def fresh():
        current()
        check(bp.plans.snapshot(g, it) == info, "stale")
    fresh()
    check(binding(c, config, target["name"]) == target, "wrong_kb")
    # Notebook identity includes headings. The original import only needed the page text.
    book = authorized_volume(it, [it["access"]], c.guard)
    check(book.snapshot == part["snapshot"] and part["generation"] == str(g.pk)
          and book.source["text_hash"] == info["text_hash"], "revision")
    header = dict(Document=info["document"], Work=src["work"], Edition=src["edition"], Asset=src["asset"],
                  Revision=src["rev"], Publication=src["revision"], Access=src["access"],
                  TextHash=info["text_hash"], FileHash=book.source["asset_hash"],
                  Model=info["model"], Count=info["expected"])
    size = online.doc_state(c, approval, header, it["title"], True)
    positions = part["positions"]
    proofs = [row["proof"] for row in positions.values()]
    pages = {}
    for row in PageTextRevision.objects.filter(applied_asset_id=it["asset"], confirmed=True,
                                               review_only=False, applied_at__isnull=False):
        n = history.adopted(row, book, staff, c.guard)["page"]
        check(n not in pages, "multiple_corrections")
        pages[n] = book.evidence([(n, 0, len(book.pages[n-1].text))])
    windows = [r for group in plan["groups"] for r in group["rows"]]
    check(len(windows) == len({r[0] for r in windows}) == approval["count"] == info["expected"], "count")
    indices = select(windows, positions, pages)
    refs, contents, batches = read_selected(c, online.document(approval), header, target["kb"],
                                           book, windows, indices, fresh)
    check(all(refs.get(k) == v for k, v in part["documents"].items()), "anchor_drift")
    routes = cut(book, proofs, refs, contents, str(g.pk), positions)
    changes = cut(book, list(pages.values()), refs, contents, str(g.pk))
    fresh()
    check(target == binding(c, config, target["name"]), "sharing")
    return dict(books=1, covered=int(bool(proofs)), batches=batches, windows=len(refs), size=size,
                routes=dict(routes), corrections=dict(changes))


def exercise(c, config, folder, sample):
    from readonly import g
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import route_documents
    from theory_jobs import Archive
    from d2_model_probe import usage
    from edition_audit import expected_documents, inventory
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        check(cursor.fetchone()[0] == "on", "not_read_only")
    confinement()
    offset = (ROOT/"usage.jsonl").stat().st_size
    before = meter(c)
    old = expected_documents(c, read(ROOT/"manifest.json"), read(ROOT/"phase3-20261224/receipt.json"))
    original = inventory(c, old, config["embedding"], c.guard)
    pilot_path = FOLDER/"public-packets.json"
    check(sha(pilot_path) == PIN, "pilot")
    approvals = [dict(read(pilot_path), access="public")] + online.checked()
    total, routes, changes = Counter(), Counter(), Counter()
    start = time.monotonic()
    staff = get_user_model().objects.get(username="stl-test-admin", is_active=True)
    with Archive(BASE/"artifacts") as store:
        parts, identity, items, access, stable = load_routes(c.guard, store, CATALOGUE)
        conf, docs, ordered, authorize = online.sp.scope(c.guard, store)
        pilot = bp.selected(items)
        check(len(approvals) == len(items) == 58 and identity["generation"] == str(g.pk)
              and {x["edition"]:x for x in [pilot]+ordered} == {x["edition"]:x for x in items}
              and approvals[0]["binding"] == binding(c, config, NAME), "unmatched")
        for num, (a, it) in enumerate(zip(approvals, [pilot]+ordered, strict=True), 1):
            def current():
                confinement()
                stable()
                staff.refresh_from_db()
                check(set(route_documents.available(staff)) == set(access)
                      and it["access"] in access, "rights")
                if it != pilot:
                    authorize(it)
                else:
                    check(it["access"] == "public", "pilot_rights")
            current()
            ed = it["edition"]
            part, = parts({ed:it["revision"]})
            if num > 1:
                path = online.DONE/(a["document"]+".json")
                check(not path.is_symlink(), "receipt_path")
                prior = read(path)
                check(prior["source"] == online.PACKETS and prior["document"] == online.document(a)
                      and prior["count"] == a["count"] and a["binding"] == conf["targets"][it["access"]], "receipt")
            result = review(c, config, store, it, a, docs["books"][ed], part, staff, current)
            if num > 1:
                check(result["size"] == prior["size"], "accounting")
            current()
            check(sample("readback"), "service")
            freeze(folder/(str(num)+".json"), result)
            routes.update(result.pop("routes"))
            changes.update(result.pop("corrections"))
            total.update(result)
            if not num % 5:
                log(folder, "progress", books=num, positions=routes["positions"], corrections=changes["positions"])
            time.sleep(.09)
        stable()
    check(total["books"] == 58 and routes["positions"] == 1148 and changes["positions"] == 2, "snapshot")
    check(before == meter(c) and not usage(ROOT/"usage.jsonl", offset)
          and original == inventory(c, old, config["embedding"], c.guard) and sample("final"), "change")
    receipt = dict(catalogue=CATALOGUE, code=sha(Path(__file__)), totals=dict(total), routes=dict(routes),
                   corrections=dict(changes), models=0, seconds=round(time.monotonic()-start, 2))
    log(folder, "complete", receipt=freeze(folder/"report.json", receipt), **receipt)


if __name__ == "__main__":
    safe(lambda:run("companion-native", exercise))

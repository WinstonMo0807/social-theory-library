"""Re-cut existing working evidence on two layouts. Read-only Django, no inference or index writes."""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_discourse_plan import guarded
from d2_prefix import safe
from d2_unseen import SHA, sha, shelf, valid
from d2_edition_proofs import load
from d2_page_witness import SOURCE


def audit(check, store):
    import context_desk as desk
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import edition_proofs as ep, page_witness as witness, window_backlinks as links
    from catalog.services.academic_reading import digest, authorized_volume, Volume
    from catalog.services.retrieval.locators import current_source_locators
    from reading.academic_reference import research_reference
    from reading import research

    items, statuses, current = shelf(check)
    documents = desk.artifact(SOURCE)
    wording = desk.artifact(documents["wording"])
    code = [sha(Path(m.__file__)) for m in (ep, ep.wording, ep.wording.speech, ep.wording.context_names)]
    valid(documents["scope"] == wording["scope"] == SHA and documents["code"] == code and
          documents["state"] == "internal_only", "snapshot")
    code.extend([sha(Path(m.__file__)) for m in (witness, links)] + [sha(Path(__file__))])
    user = get_user_model().objects.get(username="stl-test-reader", is_active=True, is_staff=False)
    totals, log = Counter(), []
    for index, item in enumerate(items, 1):
        current()
        ed = item["edition"]
        bundle = load(documents["books"][ed], desk)
        rows = load(wording["books"][ed], desk)["rows"]
        book = authorized_volume(item, statuses, check)
        valid(all(book.source[k] == v for k, v in bundle["source"].items()), "publication")
        raw = Volume(bundle["source"], book.pages, [])
        keys = sorted(bundle["anchors"])
        locs = {}
        for j in range(0, len(keys), 64):
            check()
            locs.update(current_source_locators([{"anchor_id":k} for k in keys[j:j+64]], [item["access"]]))
        valid(locs.keys() == bundle["anchors"].keys(), "stale_locator")
        current()
        def render(off):
            return witness.PageProjection(bundle, rows, raw, locs, check, withdrawn=off)
        view = render([])
        large = links.ReadingWindows(book, 780, check)
        small = links.ReadingWindows(book, 390, check)
        old, prior = large.backlinks(view, check, current)
        new, after = small.backlinks(view, check, current)
        def members(table):
            return {r for group in table.values() for r in group}
        expected = members(old)
        valid(expected == members(new) and set(prior) == set(after) == set(bundle["proofs"])
              and {v[0] for v in expected} == {r["id"] for r in view.graph.collection(kind="wiki_block")}, "lost")
        counts = Counter(books=1, windows=large.count, resized=small.count, proofs=len(after),
                         blocks=len({r[0] for r in expected}), links=len(expected))
        pairs = set()
        user.refresh_from_db()
        valid(user.is_active and not user.is_staff, "viewer")
        for j, (key, route) in enumerate(after.items()):
            if j % 32 == 0:
                check()
            record = bundle["proofs"][key]
            def path(r):
                return [p[0] for segment in r[2] for p in segment]
            counts.update(changed=int(path(route) != path(prior[key])),
                          split=int(len(set(path(route))) > 1), original_split=int(len(set(path(prior[key]))) > 1))
            if len({n for n, _, _ in record["spans"]}) <= 1:
                continue
            pairs.add(key)
            proof = book.evidence(record["spans"])
            current()
            compact = research_reference(user, book, proof)["reference"]
            valid("quote" not in compact and all("quote" not in r for r in compact["anchors"]), "body_copy")
            resolved = research.resolve_reference(compact, research.citation_reader(user), strict=True)
            valid(resolved["source_status"] == "available" and research.compact_reference(resolved) == compact
                  and resolved["quote"] == "\n".join(small.reopen(proof, route)), "selection")
            counts.update(cross=1, cross_split=int(len(set(path(route))) > 1))
        counts["cross_blocks"] = len({b for b, _, _, k in expected if k in pairs})
        if expected:
            # Simulate loss of the second page of a real proof if available.
            subject = sorted(pairs or set(after))[0]
            page = bundle["proofs"][subject]["spans"][-1][0]
            lost = {uid for uid, value in bundle["proofs"].items() if any(n == page for n, _, _ in value["spans"])}
            hidden = {r[0] for r in expected if r[-1] in lost}
            masked, kept = small.backlinks(render([book.pages[page-1].key]), check, current)
            valid(members(masked) == {r for r in expected if r[0] not in hidden} and not lost.intersection(kept),
                  "visibility")
            valid(small.backlinks(render([]), check, current) == (new, after), "restore")
            counts.update(withdrawals=1, lost_blocks=len(hidden), restored=len(hidden),
                          cross_withdrawal=int(bool(pairs)))
        current()
        row = dict(snapshot=book.snapshot, counts=dict(counts), before=digest([old, prior]), after=digest([new, after]),
                   identities=digest(sorted(expected)), code=code)
        store.put(digest(row), row)
        log.append(digest(row))
        totals.update(counts)
        if not index % 4 or index == len(items):
            print(index, totals["proofs"], totals["cross"], totals["blocks"], flush=True)
            sleep(.4)
    current()
    receipt = dict(books=log, source=SOURCE, scope=SHA, counts=dict(totals), code=code, state="diagnostic")
    store.put(digest(receipt), receipt)
    valid(desk.artifact(digest(receipt)) == receipt, "readback")
    print(digest(receipt), dict(totals), flush=True)


if __name__ == "__main__":
    safe(lambda: guarded("window-backlinks", audit))

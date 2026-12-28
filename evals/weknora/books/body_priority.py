"""Use verified printed chapter starts for scheduling only. Keep every group and warning."""
from argparse import ArgumentParser, Namespace
from pathlib import Path

from books import check_outline as outline, compile_book, shelf_step
from contexts.session import protected, safe
from d2_discourse_plan import PILOT, SHA, key, sha, valid
from d2_scholar_trial import limited

OUTLINE = "4071c4167e4b666964ba09de964c2d8bef6a0afec05afaa40f9484117f455597"
PILOTS = "8e8bcfabf4bcce8a1e2a9f03749aa2595e6a34e6261913dafb9a01f6a9608e49"


def starts(book, rows, samples):
    from catalog.services.retrieval import chapter_map
    candidates = []
    for j, row in enumerate(rows):
        anchor = row["anchor"]
        if not anchor or row["match"] not in ("literal", "punctuation"):
            continue
        title, = book.verify(anchor)
        match = chapter_map.CHAPTER.match(chapter_map.tight(title))
        if not match:
            continue
        sample = samples[str(j)]
        glyph = sample["state"] in ("direct","margins") and sample["point"] in ("same","page_only")
        if glyph:
            valid(sample["ref"] == anchor["id"] and sample["page"] == row["page"], "different_title")
        elif not (sample["state"] == "scan" and row["match"] == "literal" and
                  row["block"] == "whole" and row["point"] == "same"):
            continue
        s, = anchor["segments"]
        valid(s["page_number"] == row["page"], "wrong_page")
        candidates.append(((s["page_number"],s["start"]), anchor["id"], "glyph" if glyph else "block"))
    return sorted(candidates)


def pick(groups, runs, titles):
    """Prefer an exact numbered opening. Do not treat a nearby chapter number inside a guide as an opening."""
    candidates = []
    for row in groups:
        if row["stage"] not in ("first", "second") or row["kind"] not in ("chapter", "provisional"):
            continue
        run = runs[row["root"]]
        first = tuple(run["start"])
        valid(run["kind"] == row["kind"], "different_kind")
        previous = [t for t in titles if t[0] <= first]
        if not previous:
            continue
        start, anchor, proof = previous[-1]
        exact = first == start
        if not exact and (first[0] != start[0] or proof != "block"):
            continue
        valid(len([t for t in titles if t[0] == start]) == 1, "duplicate_opening")
        choice = dict(row, opening=anchor, evidence=proof, exact_start=exact, physical=start[0])
        # Continue a second pass, then finish chapters in printed order. A partial first
        # pass much later in the book must not starve the earlier, ready-to-reread text.
        candidates.append(((not exact, not row["second"], first), choice))
    if candidates:
        return min(candidates, key=lambda p:p[0])[1]


def focus(plan, items, access, receipt, fetch, current, watch):
    from catalog.services import academic_reading as ar
    from catalog.services.retrieval import chapter_map
    source = fetch(OUTLINE)
    witness = fetch(PILOTS)
    valid(source["inventory"] == outline.SEAL and source["shelf"] == SHA
          and source["receipts"].keys() == receipt["books"].keys() and witness["parent"] == OUTLINE
          and not source["publication"] and not witness["publication"] and not plan["resume"]
          and plan["source"] == key(receipt), "different_audit")
    selected, missing = [], []
    for n in PILOT:
        current()
        item = items[n-1]
        ed = item["edition"]
        book = ar.authorized_volume(item, access, watch)
        part = fetch(receipt["books"][ed])
        atlas = fetch(fetch(part["queue"])["atlas"])
        row = fetch(*source["receipts"][ed])
        sample = fetch(witness["pilots"][str(n)])
        valid(part["ordinal"] == n == row["source"]["ordinal"] and sample["edition"] == ed
              and sample["baseline"] == key(row) and row["source"]["edition"] == ed
              and row["source"]["snapshot"] == atlas["snapshot"] == book.snapshot == part["entry"]["snapshot"],
              "changed_pilot")
        titles = starts(book, row["rows"], sample["samples"])
        choice = pick([r for r in plan["groups"] if r["book"] == n], atlas["runs"], titles)
        if choice:
            selected.append(choice)
        else:
            missing.append(n)
        del book
    current()
    return dict(plan, base=key(plan), order=selected, priority="numbered", unavailable=missing,
                catalogue=OUTLINE, glyphs=PILOTS, selection=[sha(Path(__file__)),sha(Path(chapter_map.__file__))])


def run(check, store, after):
    watch, _ = limited(store, check)
    plan, items, access, receipt, current = shelf_step.prepare(watch, store, Namespace(after=after,resume=None))
    fetch = compile_book.fetcher(store)
    result = focus(plan, items, access, receipt, fetch, current, watch)
    current()
    uid = key(result)
    store.put(uid, result)
    valid(fetch(uid) == result, "lost_plan")
    print("numbered", uid, [(r["book"],r["root"],r["physical"],r["stage"],r["evidence"],r["exact_start"])
                            for r in result["order"]], "unavailable", result["unavailable"], flush=True)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--after", required=True)
    args = cli.parse_args()
    safe(lambda:protected("body-priority", False, lambda check,store:run(check,store,args.after)))

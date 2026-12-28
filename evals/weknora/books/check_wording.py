"""Measure source-only fallback separately, never adding an edge to production retrieval."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
import resource

from books import term_census, revisit_losses
from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_scholar_trial import limited


def inspect(review, wanted, old, prior, watch):
    from catalog.services.research import book_wording as bw
    book = review.book
    paths, targets, drafts, longer, strong, results = set(), set(), set(), set(), set(), []
    counts = Counter()
    for graph, node, left, right, line, cues in bw.paths(review, wanted, watch):
        watch()
        uid, target = node["subject"], node["target"]
        n = line["segments"][0]["page_number"]
        valid(uid in wanted and node["id"] not in paths and target == line["id"]
              and n not in review.input_pages[uid] and not node["publication_eligible"]
              and not node["retrieval_eligible"] and not node["speaker_verified"], "bad_path")
        phrase = "".join(book.verify(left))
        valid(phrase == "".join(book.verify(right)) and len(phrase) == node["length"]
              and all(k in bw.echoes.argument_roles.nearby(book, line, right)
                      and book.verify(signal) for k,signal in cues.items()), "unbound_signal")
        valid(all(node["id"] in graph.affected([ref]) for ref in
                  (uid, left["id"], right["id"], line["id"], book.snapshot,
                   line["segments"][0]["page_id"], *(s["id"] for s in cues.values()))), "lost_backlink")
        if not paths:
            valid(not any(x[1]["id"] == node["id"] for x in
                          bw.paths(review, {uid}, watch, withdrawn={left["id"]})), "retired_ref")
        paths.add(node["id"])
        targets.add(target)
        drafts.add(uid)
        if len(phrase) > 4:
            longer.add(uid)
            strong.add(target)
        counts["four" if len(phrase)==4 else "longer"] += 1
        results.append([uid, target, node["id"], len(phrase)])
    counts.update(eligible=len(wanted), linked=len(drafts), only_four=len(drafts-longer),
                  locations=len(targets), new_locations=len(targets-old),
                  longer_new_locations=len(strong-old), recent=len(wanted-prior),
                  recent_linked=len(drafts-prior), recent_longer=len(longer-prior))
    return dict(counts=dict(counts), results=results)


def select_units(reasons, old, summary, recent_only):
    wanted = {uid for uid, reason in reasons.items() if reason == "no_matching_term"}
    valid(len(wanted) == summary["counts"].get("no_matching_term", 0)
          and len(wanted-old) == summary["added"].get("no_matching_term", 0), "different_units")
    return wanted-old if recent_only else wanted


def run(check, store, loss_id, recent_only=False):
    from catalog.services.research import book_wording as bw, book_revisit as br, reading_attribution as ra
    import book_review_desk as ui
    start = monotonic()
    watch, budget = limited(store, check)
    loss = ui.artifact(loss_id)
    base = ui.artifact(loss["report"])
    items, select, current, context = term_census.environment(base["source"], watch)
    code = [sha(Path(m.__file__)) for m in (ui, br, br.terms, br.argument_roles, ra)]
    valid(all(context[k] == base[k] for k in context) and code == base["code"]
          and loss["publication"] is False and loss["academic_acceptance"] is None
          and loss["code"] == sha(Path(revisit_losses.__file__)), "different_snapshot")
    rule = key([loss_id, recent_only, code, sha(Path(__file__)), sha(Path(term_census.__file__)),
                sha(Path(bw.__file__)), sha(Path(bw.echoes.__file__)), sha(Path(bw.echoes.look.__file__))])
    policy = ui.artifact(base["layout"])
    old = set(ui.artifact(loss["previous"])["result"]["units"])
    field = "added" if recent_only else "counts"
    expected = {n for n, row in loss["books"].items()
                if not recent_only or row[field].get("no_matching_term", 0)}
    totals, books = Counter(), {}
    for n,item in enumerate(items,1):
        current()
        ed = item["edition"]
        if str(n) not in loss["books"]:
            valid(ed not in base["eligible"], "missing_book")
            continue
        if str(n) not in expected:
            continue
        records = []
        edition, _ = select(n, {item["work"]}, packets=records)
        view = br.Revisit(edition, records, set(policy["by_edition"].get(ed, ())), watch)
        wanted = select_units(revisit_losses.explain(view, watch), old, loss["books"][str(n)], recent_only)
        result = inspect(view, wanted, set(base["targets"][ed]), old, watch)
        result.update(rule=rule, snapshot=view.book.snapshot, edition=ed, selection=key(sorted(wanted)))
        current()
        store.put(key(result), result)
        books[str(n)] = key(result)
        counts = result["counts"]
        totals.update(counts)
        if n in (2, 4, 35, 46):
            print(n, counts, flush=True)
        if len(books) % 4 == 0:
            budget.measure(0, "wording")
            print("checked", len(books), flush=True)
        del view, records, edition
    current()
    valid(totals["eligible"] == loss[field].get("no_matching_term", 0) and books.keys() == expected,
          "missing_drafts")
    report = dict(rule=rule, loss=loss_id, recent_only=recent_only, books=books, counts=dict(totals), publication=False,
                  academic_acceptance=None)
    store.put(key(report), report)
    print(key(report), dict(totals), round(monotonic()-start,3),
          resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, flush=True)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--loss", required=True, help="Matching first-unmet-condition report")
    cli.add_argument("--recent-only", action="store_true", help="Only the new drafts without a term hit")
    args = cli.parse_args()
    safe(lambda: protected("wording", False, lambda check, store: run(check, store, args.loss, args.recent_only)))

"""Check the full-page pass against an existing frozen source-only comparison."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import resource
from time import monotonic

from books import check_wording, revisit_losses, term_census
from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_scholar_trial import limited


def run(check, store, reference, limit):
    import book_review_desk as ui
    from catalog.services.research import book_revisit as br, reading_attribution as ra, wording_inventory as wi
    start = monotonic()
    watch, budget = limited(store, check)
    prior = ui.artifact(reference)
    loss = ui.artifact(prior["loss"])
    base = ui.artifact(loss["report"])
    items, select, current, context = term_census.environment(base["source"], watch)
    bw = wi.bw
    code = [sha(Path(m.__file__)) for m in (ui, br, br.terms, br.argument_roles, ra)]
    recent = prior["recent_only"]
    field = "added" if recent else "counts"
    expected = {n for n, row in loss["books"].items() if row[field].get("no_matching_term", 0)}
    rule = key([prior["loss"], recent, code, sha(Path(check_wording.__file__)), sha(Path(term_census.__file__)),
                sha(Path(bw.__file__)), sha(Path(bw.echoes.__file__)), sha(Path(bw.echoes.look.__file__))])
    valid(all(context[k] == base[k] for k in context) and code == base["code"] and rule == prior["rule"]
          and all(row["publication"] is False and row["academic_acceptance"] is None
                  for row in (prior, loss, base)) and loss["code"] == sha(Path(revisit_losses.__file__))
          and expected == prior["books"].keys(), "changed_reference")
    signature = key([reference, sha(Path(__file__)), sha(Path(wi.__file__)), wi.rt.ctx.PROTOCOL])
    old = set(ui.artifact(loss["previous"])["result"]["units"])
    layout = ui.artifact(base["layout"])
    totals, reasons, lengths, books = Counter(), Counter(), Counter(), {}
    opened = 0
    for sn in sorted(expected, key=int):
        current()
        n = int(sn)
        item = items[n-1]
        ed = item["edition"]
        ref = ui.artifact(prior["books"][sn])
        valid(ref["edition"] == ed and ref["rule"] == rule, "wrong_edition")
        token = key([signature, sn, ed, prior["books"][sn]])
        saved = store.get(token)
        if saved is None:
            if opened >= limit:
                print("partial", len(books), "next", sn, "opened", opened, flush=True)
                return
            records = []
            source, _ = select(n, {item["work"]}, packets=records)
            blocked = wi.rt.disputed_for(layout, ed, records)
            view = br.Revisit(source, records, blocked, watch)
            selected = check_wording.select_units(revisit_losses.explain(view, watch), old,
                                                  loss["books"][sn], recent)
            valid(ref["selection"] == key(sorted(selected)) and ref["snapshot"] == view.book.snapshot,
                  "different_drafts")
            saved = dict(signature=signature, edition=ed, snapshot=view.book.snapshot,
                         **wi.inventory(view, selected, watch))
            opened += 1
            del source, view, records
        signals = sorted([uid, target, size] for uid, target, _, size in ref["results"])
        valid(saved["signature"] == signature and saved["edition"] == ed and saved["snapshot"] == ref["snapshot"]
              and ref["selection"] == key(sorted(saved["reasons"])) and saved["signals"] == signals
              and saved["examples"].keys() == {u for u, r in saved["reasons"].items() if r in wi.STAGES[4:]}
              and {u for u,r in saved["reasons"].items() if r == "local_signal"} == {r[0] for r in signals},
              "different_signal_results")
        current()
        store.put(token, saved)
        books[sn] = dict(token=token, digest=key(saved))
        totals.update(saved["counts"])
        reasons.update(saved["reasons"].values())
        lengths.update(e["length"] for e in saved["examples"].values())
        print("edition", n, dict(Counter(saved["reasons"].values())), flush=True)
        if opened and opened % 4 == 0:
            budget.measure(0, "wording-inventory")
    current()
    valid(sum(reasons.values()) == prior["counts"]["eligible"] == loss[field].get("no_matching_term", 0)
          and reasons["local_signal"] == prior["counts"]["linked"], "incomplete_inventory")
    report = dict(signature=signature, reference=reference, books=books, counts=dict(totals),
                  reasons=dict(reasons), longest={str(k): v for k, v in lengths.items()},
                  publication=False, academic_acceptance=None)
    store.put(key(report), report)
    print("opened", opened, key(report), dict(totals), dict(reasons), dict(lengths),
          round(monotonic()-start, 3), resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, flush=True)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--reference", required=True, help="check_wording receipt on this snapshot")
    cli.add_argument("--books", type=int, choices=range(5), default=1)
    args = cli.parse_args()
    safe(lambda: protected("wording-inventory", False, lambda check, store: run(check, store, args.reference, args.books)))

"""Revalidate earlier argument comparisons when other chapters advance.

Run after collect_register. Never repick a different sentence, call a model or
carry a reading right forward. A preview and an identical replay precede activation.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import term_census
from contexts.session import protected, safe
from d2_discourse_plan import BASE, MODEL, desk, key, sha, valid
from d2_scholar_trial import limited


def paired(old, current, baseline, staged):
    """A truncated baseline may accompany a complete two-pass reading, never the reverse."""
    for result, plan in ((old, baseline), (current, staged)):
        valid(result["plan"] == key(plan) and all(result[k] == plan[k] == current[k]
              for k in ("scope", "model", "register")) and result["publication"] is False
              and result["academic_acceptance"] is None and plan["publication"] is False
              and plan["academic_acceptance"] is None, "wrong_parent")
    valid(key(old) == staged["control"] and baseline["opening"] == staged["opening"]
          and baseline["summary"] == staged["summary"] and current["model"] == MODEL
          and not current["holds"] and old["books"].keys() <= current["books"].keys()
          and len(staged["requests"]) == len(current["books"]) > 0
          and baseline["requests"].keys() == staged["requests"].keys()
          and old["holds"].keys() <= staged["requests"].keys(), "unpaired_comparison")
    for n, req in staged["requests"].items():
        a = baseline["requests"][n]
        valid(str(int(n)) == n and 1 <= int(n) <= 58 and len(req) == len(a) == 3
              and req[0] == a[0], "different_window")
        if n in old["holds"]:
            h, why = old["holds"][n]
            valid(why == "incomplete" and h in a[1:], "unknown_hold")


def summary(books):
    """Recount only retained cards. Calls are referenced historical replies."""
    total = Counter()
    for rows in books.values():
        row, = rows
        total.update(windows=1, sentences=len(row["originals"]), links=len(row["links"]))
        for link in row["links"]:
            total.update(proposals=len(link["links"]), repeated=int(len(link["links"]) == 2))
        for chain, decisions in zip(row.get("steps", ()), row.get("decisions", ()), strict=True):
            total.update(calls=len(chain), decisions=len(decisions), explanations=len(chain)-1)
            for _, _, detail, state in decisions:
                total.update(expanded=int(detail is not None), disputed=int(state == "作用有分歧"),
                             missing_text=int(state == "表述不全"), open=int(state == "待核"),
                             background=int(state == "只作背景"), unlinked=int(state == "无直接联系"))
    return dict(total)


def snapshot(result, plan, eligible, register, scope, protocol, *, control=None):
    """Keep immutable rows verbatim and label this a replay, not a new trial."""
    valid(eligible and len(set(eligible.values())) == len(eligible)
          and eligible.keys() <= plan["requests"].keys(), "invalid_selection")
    books = {ed:result["books"][ed] for ed in eligible.values() if ed in result["books"]}
    holds = {n:result["holds"][n] for n in eligible if n in result["holds"]}
    valid(all((ed in books) != (n in holds) for n, ed in eligible.items()), "missing_pair")
    requests = {n:plan["requests"][n] for n in eligible}
    for n, ed in eligible.items():
        if ed in books:
            row, = books[ed]
            valid(row["window"] == requests[n][0], "wrong_card")
    header = dict(scope=scope, register=register, model=result["model"], publication=False,
                  academic_acceptance=None, replay_of=key(result))
    replay = dict(header, opening=plan["opening"], requests=requests, program=protocol,
                  summary={"rechecked":sorted(eligible, key=int)}, prior_plan=result["plan"])
    if control:
        replay.update(control=control, staged=result["version"])
    updated = dict(header, version=result["version"], plan=key(replay), books=books, holds=holds,
                   counts=summary(books))
    return replay, updated


def reopen(edition, records, part, index, blocked, request, baseline, staged, check):
    """The window key binds all input sentences, packets, scope, revision and draft IDs."""
    from catalog.services.research import chapter_arguments as ca, argument_steps as steps
    n = str(part["ordinal"])
    target = request[0]
    window = next((w for w in ca.windows(edition.view, part, index, records, blocked, check)
                   if w.key() == target), None)
    if not window:
        return False
    ed = part["edition"]
    valid(staged["books"][ed][0]["window"] == target and
          all(steps.screen(edition.book, window, MODEL, v)[0] == request[v+1] for v in range(2)),
          "different_screen")
    handles = baseline["requests"][n]
    valid(any(all(ca.request(edition.book, window, MODEL, v, limit=cap)[0] == handles[v+1]
                  for v in range(2)) for cap in (720, 1200)), "different_baseline")
    return True


def run(check, store, args):
    from catalog.services.research import (argument_history as history, argument_steps as steps,
                                           chapter_arguments as ca, reading_register as rr)
    import book_review_desk as ui
    watch, _ = limited(store, check)
    items, select, current, context = term_census.environment(args.after, watch)
    scope = {k:context[k] for k in ("source", "knowledge", "layout")}
    register = desk.last(BASE/rr.STATUS)
    head = desk.last(BASE/ca.STATUS)
    index = rr.available(register, scope, ui.artifact)
    valid(index and head and head["state"] == steps.VERSION and
          head["checkpoint"] in (args.previous, args.record), "moved_head")
    prior = ui.artifact(args.previous)
    staged = ui.artifact(prior["plan"])
    old = ui.artifact(staged["control"])
    baseline = ui.artifact(old["plan"])
    paired(old, prior, baseline, staged)
    valid(prior["version"] == steps.VERSION and old["version"] == ca.VERSION and
          prior["scope"] != scope and prior["register"] != register["checkpoint"], "not_stale")
    if head["checkpoint"] == args.previous:
        valid(ca.available(head, prior["scope"], prior["register"], ui.artifact) == prior,
              "changed_previous_head")
    else:
        active = ca.available(head, scope, register["checkpoint"], ui.artifact)
        valid(active and active["replay_of"] == args.previous, "unrelated_replay")

    def guard():
        current()
        valid(register == desk.last(BASE/rr.STATUS) and head == desk.last(BASE/ca.STATUS), "moved_head")

    def program():
        return [sha(Path(m)) for m in (__file__, ca.__file__, history.__file__, steps.__file__,
                                       rr.__file__, term_census.__file__, ui.__file__)]
    code = program()
    layout = ui.artifact(scope["layout"])
    eligible, changed = {}, []
    cards = {}
    for n, request in staged["requests"].items():
        guard()
        item = items[int(n)-1]
        ed = item["edition"]
        valid(ed in prior["books"] and (ed in old["books"]) != (n in old["holds"]),
              "wrong_edition")
        point = index["index"][ed]
        part = ui.artifact(point["part"])
        active_index = ui.artifact(point["register"])
        packets = []
        edition, _ = select(int(n), {item["work"]}, packets=packets)
        valid(part["ordinal"] == int(n) and part["edition"] == ed and
              active_index["part"] == point["part"] and active_index["snapshot"] == edition.book.snapshot
              and ui.artifact(part["queue"])["model"] == MODEL, "wrong_source")
        if reopen(edition, packets, part, active_index, layout["contexts"], request, baseline, prior, watch):
            # Reconstruct both historical projections on today's validated original, not cached text.
            card, = history.cards(edition.view, part, active_index, packets, layout["contexts"],
                                  prior, ui.artifact, "", watch)
            valid(card["id"] == key(prior["books"][ed][0]), "unbound_card")
            eligible[n] = ed
            cards[n] = card["id"]
        else:
            changed.append(n)
        del packets, edition, active_index, part
    guard()
    if not eligible:
        valid(not args.record, "no_current_cards")
        print("unavailable", len(changed))
        return
    ref = register["checkpoint"]
    first, comparison = snapshot(old, baseline, eligible, ref, scope, code)
    plan, result = snapshot(prior, staged, eligible, ref, scope, code, control=key(comparison))
    paired(comparison, result, first, plan)
    guard()
    for value in (first, comparison, plan, result):
        store.put(key(value), value)
        valid(ui.artifact(key(value)) == value, "lost_replay")
    for n, ed in eligible.items():
        guard()
        retained, hold = history.reports(result, int(n), ed, ui.artifact)
        valid(retained == comparison and (hold is not None) == (n in old["holds"]), "lost_baseline")
    valid(code == program(), "changed_program")
    stamp = key(result)
    target = dict(state=steps.VERSION, scope=scope, register=ref, checkpoint=stamp)
    valid(ca.available(target, scope, ref, ui.artifact) == result, "invalid_projection")
    guard()
    if args.record:
        valid(args.record == stamp, "changed_replay")
        if head["checkpoint"] != stamp:
            desk.append(BASE, ca.STATUS, target)
        current()
        valid(target.items() <= desk.last(BASE/ca.STATUS).items() and register == desk.last(BASE/rr.STATUS),
              "wrong_checkpoint")
    print("rebound", stamp, key(comparison), "kept", sorted(eligible, key=int),
          "changed", sorted(changed, key=int), "cards", key(cards), "counts", result["counts"],
          "recorded", bool(args.record), "new_calls", 0, flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--previous", required=True, help="Prior staged comparison at the active head")
    parser.add_argument("--after", required=True, help="Current reading receipt")
    parser.add_argument("--record", help="Digest of a successful preview on the same shelf")
    args = parser.parse_args()
    safe(lambda: protected("renew-arguments", False, lambda check, store: run(check, store, args)))

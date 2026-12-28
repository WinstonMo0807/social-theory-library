"""Account for every draft, including the ones for which same-edition term following yields nothing."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import term_census
from contexts.session import protected, safe
from d2_discourse_plan import key, sha, valid
from d2_scholar_trial import limited

PREVIOUS = "284b53d338a0eb360a3e0cbe39d28581ad77314eb4e423d4e2aab9c0b9a93a16"


def explain(view, check):
    """An exclusive first unmet condition per visible draft. No model words in the search."""
    source = view.source
    result = {uid:"unavailable_context" for uid in source.parents}
    for uid, part in source.uses:
        if uid in view.input_pages and part["role"] == "supports":
            result[uid] = "no_matching_term"
    order = ("no_matching_term", "non_object_or_work", "same_context_only", "no_local_cue", "linked")
    for group, seeds in source.seeds.items():
        check()
        for seed in seeds:
            if seed.unit not in view.input_pages or seed.part["role"] != "supports":
                continue
            source.verify(seed.hit)
            stage = 1
            if group[0] == "object" and group[1] != "work":
                stage = 2
                for hit in source.mentions[group]:
                    check()
                    if hit.page not in view.input_pages[seed.unit]:
                        stage = 3
                        if view._target(hit):
                            stage = 4
                            break
            result[seed.unit] = order[max(stage, order.index(result[seed.unit]))]
    return result


def validated(saved,rule,ed,count,active,seen,linked,visible):
    """Checkpointed reasons can only describe the exact same private trial and edition."""
    reasons = saved["reasons"]
    allowed = {"linked","layout_hold","attribution_hold","unavailable_context","no_matching_term",
               "non_object_or_work","same_context_only","no_local_cue"}
    valid(saved["rule"]==rule and saved["edition"]==ed and len(reasons)==count
          and reasons.keys()<=active.keys() and not seen.intersection(reasons)
          and set(reasons.values())<=allowed,"changed_loss_slice")
    valid(all((uid in visible)==(step!="layout_hold") for uid,step in reasons.items())
          and linked=={uid for uid,step in reasons.items() if step=="linked"},"different_candidates")
    return reasons


def run(check, store, report_id, previous=PREVIOUS, books_limit=None):
    import book_review_desk as ui
    from catalog.services.research import book_revisit as br, reading_attribution as ra
    watch, budget = limited(store, check)
    report = ui.artifact(report_id)
    items, select, current, context = term_census.environment(report["source"], watch)
    code = [sha(Path(m.__file__)) for m in (ui, br, br.terms, br.argument_roles, ra)]
    valid(all(context[k] == report[k] for k in context) and code == report["code"]
          and report["publication"] is False and report["academic_acceptance"] is None
          and set(report["paths"]) == {i["edition"] for i in items}, "wrong_revisits")
    policy = ui.artifact(context["layout"])
    old, new = [ui.artifact(k)["result"]["units"] for k in (previous, context["knowledge"])]
    valid(old.items() <= new.items(), "unexpected_replacement")
    source = ui.artifact(context["source"])
    seen, losses, delta = set(), Counter(), Counter()
    books = {}
    opened = 0
    rule = key([report_id,previous,code,context,sha(Path(__file__)),sha(Path(term_census.__file__))])
    for n, item in enumerate(items, 1):
        current()
        ed = item["edition"]
        count = ui.artifact(source["books"][ed])["summary"]["counts"]["drafts"]
        valid((ed in report["eligible"]) == bool(count), "changed_count")
        if not count:
            valid(not report["paths"][ed], "phantom_path")
            continue
        token = key(["revisit-loss",rule,n,ed,source["books"][ed]])
        saved = store.get(token)
        if saved is None:
            if books_limit is not None and opened>=books_limit:
                print("partial",len(books),"next",n,"opened",opened,flush=True)
                return
            records = []
            edition,summary = select(n,{item["work"]},packets=records)
            blocked = br.terms.disputed_for(policy,ed,records)
            view = br.Revisit(edition,records,blocked,watch)
            reasons = explain(view,watch)
            all_ids = [e["unit"]["id"] for packet in records for e in packet["entries"]]
            valid(len(all_ids)==len(set(all_ids))==count,"missing_unit")
            held = set(summary["titles"])
            valid(not held.intersection(reasons) and held | reasons.keys()
                  ==set(all_ids) & policy["disputed"]["units"].keys(),"unaccounted_hold")
            for uid in all_ids:
                reasons.setdefault(uid,"attribution_hold" if uid in held else "layout_hold")
            saved = dict(rule=rule,edition=ed,reasons=reasons)
            del edition, records, view
            opened += 1
        linked = {uid for uses in report["paths"][ed].values() for uid in uses}
        reasons = validated(saved,rule,ed,count,new,seen,linked,policy["disputed"]["units"])
        current()
        store.put(token,saved)
        seen.update(reasons)
        total = Counter(reasons.values())
        added = Counter(step for uid, step in reasons.items() if uid not in old)
        books[str(n)] = dict(counts=dict(total), added=dict(added))
        losses.update(total)
        delta.update(added)
        current()
        if len(books) % 4 == 0:
            budget.measure(0, "revisit-losses")
            print("checked", len(books), sum(losses.values()), flush=True)
    current()
    valid(seen == new.keys() and sum(delta.values()) == len(new)-len(old)
          and ui.term_guide()[2].fingerprint==context["vocabulary"], "scope_lost")
    print("opened",opened,flush=True)
    data = dict(report=report_id, previous=previous, code=sha(Path(__file__)), counts=dict(losses),
                added=dict(delta), books=books, publication=False, academic_acceptance=None)
    store.put(key(data), data)
    print(key(data), data["counts"], data["added"], flush=True)
    for n in ("2", "35", "46", "4"):
        print(n, books.get(n), flush=True)


if __name__ == "__main__":
    p = ArgumentParser()
    p.add_argument("--report", required=True)
    p.add_argument("--previous", default=PREVIOUS, help="Earlier knowledge receipt in this shelf")
    p.add_argument("--books",type=int,choices=range(9),help="New editions to inspect. Zero replays saved counts.")
    args = p.parse_args()
    safe(lambda: protected("revisit-losses",False,
                           lambda check,store:run(check,store,args.report,args.previous,args.books)))

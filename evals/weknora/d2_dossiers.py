"""Reconcile authenticated Wiki blocks with real revision pages, one edition at a time."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import time

from d2_work import BASE, TrialGuard, desk, shelf, volume
from d2_verify import SNAPSHOTS
from deep_read import SHA


def compile_lists(check):
    items, access, scope = shelf(check)
    import context_desk
    from theory_jobs import Archive
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import context_dossiers as cd
    from catalog.services.retrieval.compiled_evidence import identity

    start = time.monotonic()
    works = {i["work"] for i in items}
    index = MentionIndex(vocabulary(works))
    books = cd.Dossiers(index, {i["edition"]: i for i in items})
    counts = Counter()
    kinds = defaultdict(Counter)

    def current():
        scope()
        ensure(MentionIndex(vocabulary(works)).fingerprint == index.fingerprint, "lexicon_changed")

    with Archive(BASE / "artifacts") as store:
        def sealed(key):
            data = store.get(key)
            ensure(data and digest(data) == key, "bad_receipt")
            return data

        manifest = sealed(context_desk.MANIFEST)
        links = sealed(SNAPSHOTS["links"])
        ensure(manifest["complete"] and links["scope"] == manifest["scope"] == SHA
               and links["lexicon"] == manifest["lexicon"] == index.fingerprint
               and sha256(Path(cd.ctx.__file__).read_bytes()).hexdigest() == manifest["code"]
               and len(items) == len(links["keys"]) == len(manifest["books"]), "changed_inputs")
        for i, item in enumerate(items):
            if i and i % 4 == 0:
                current()
                time.sleep(.5)
            book, _ = volume(item, access, store, check, scope)
            source = manifest["books"][item["edition"]]
            guide = store.get(source["key"])
            ensure(identity(guide) == source["body"], "guide_changed")
            counts["mentions"] += books.add(book, guide, sealed(links["keys"][i]), check)
            scope()
            if (i+1) % 4 == 0 or i+1 == len(items):
                print("editions", i+1, "checked", counts["mentions"], flush=True)
        current()
        ensure(counts["mentions"] == manifest["counts"]["mentions"], "missing_mentions")
        expected = {(e["kind"], e["target"]): {m for s in e["sources"] for m in s["blocks"]}
                    for e in sealed(links["backlinks"])}
        ensure(books.groups.keys() == expected.keys(), "wrong_backlinks")
        views, locations, receipts = {}, {}, []
        for n, target in enumerate(sorted(books.groups)):
            check()
            if n % 20 == 0:
                current()
            view = books.view(target)
            ensure(len(view["blocks"]) == len(expected[target]) and
                   set(view["blocks"]) == expected[target], "incomplete_backlinks")
            views[target] = view
            group = books.groups[target]
            counts.update(targets=1, cross_work=int(view["works"] > 1),
                          uncertain=view["uncertain_forms"], **{k: 1 for k in view["examples"]})
            kinds["targets"][target[0]] += 1
            for mode in view["examples"]:
                kinds[mode][target[0]] += 1
            for r in group:
                if r.cues:
                    locations.setdefault(r.edition, r)
            graph = books.notebook(target)
            ensure(len(graph.collection(kind="context_note")) == len(group)
                   and len(graph.collection(kind="reading_pair")) == len(view["examples"]), "projection_gap")
            pairs = []
            for pair in graph.collection(kind="reading_pair"):
                parents = [graph.nodes[k] for k in pair["parents"]]
                for parent in parents:
                    check()
                    cue = parent["cues"][0][1]
                    ensure(pair["id"] in graph.affected([cue]), "missing_dependency")
                    changed = books.view(target, withdrawn=[cue])
                    ensure(not changed or parent["parents"][0] not in changed["blocks"], "stale_pair")
                    counts["pair_side_holds"] += 1
                pairs.append(dict(pair=pair, notes=parents))
            page = dict(listing=view, samples=pairs)
            key = digest(page)
            check()
            store.put(key, page)
            receipts.append(key)
        current()
        # Withhold one whole context span per available edition. Check the reverse
        # lookup against an independent scan, including overlaps shared by targets.
        held = {r.sentence for r in locations.values()}
        affected = books.affected(held)
        counts.update(editions_held=len(locations), targets_rebuilt=len(affected))
        for target, rows in books.groups.items():
            check()
            remaining = {r.mention for r in rows if
                         not held.intersection([r.mention, r.proof, r.sentence, *(c[1] for c in r.cues)])}
            before = views[target]
            after = books.view(target, withdrawn=held) if target in affected else before
            ensure(remaining == set(after["blocks"] if after else ())
                   and (target in affected) == (after != before)
                   and before == books.view(target), "nonlocal_invalidation")
            counts["hidden"] += len(rows) - len(remaining)
        current()
        report = dict(scope=SHA, links=SNAPSHOTS["links"], guide=context_desk.MANIFEST,
                      code=sha256(Path(cd.__file__).read_bytes()).hexdigest(),
                      runner=sha256(Path(__file__).read_bytes()).hexdigest(),
                      pages=receipts, counts=dict(counts), by_kind=dict(kinds),
                      state="unlinked_mentions", judgments=None, model_calls=0)
        key = digest(report)
        store.put(key, report)
        size = sum((BASE/"artifacts"/(k+".json")).stat().st_size for k in [key, *receipts])
        current()
    return dict(receipt=key, counts=counts, kinds=dict(kinds), bytes=size,
                seconds=round(time.monotonic()-start, 2),
                process_maxrss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


if __name__ == "__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE, "context-dossiers") as monitor:
            def check():
                monitor.check()
                if desk.request(BASE) != "release":
                    raise InterruptedError("operator")
            result = compile_lists(check)
        print(json.dumps(result))
    except InterruptedError:
        raise SystemExit(42)

"""Build one private graph-to-window map per current edition. No model or production writes."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic, sleep

from d2_excerpt_windows import (BASE, MODEL, SHELF, STATUS, desk, fetch, key, safe, guarded, shelf,
                                valid, volume, program, linked_reading, inventory, summary, independent,
                                sha, locked, current_windows)
from d2_voice_scope import lexicon


def code():
    from catalog.services.retrieval import reading_routes as routes, ordered_recall as rr
    from catalog.services.retrieval import excerpt_windows, scholarly_context, section_recall, wiki_match
    import d2_excerpt_windows
    return [sha(Path(m.__file__)) for m in (routes, routes.rb, excerpt_windows, rr, rr.links, rr.links.ar,
            scholarly_context, section_recall, wiki_match, d2_excerpt_windows)] + [sha(Path(__file__))]


def authority(check, store, stamp):
    from catalog.services.retrieval import ordered_compilation as oc
    from catalog.services.discovery_projection import verify_generation_index
    from readonly import g
    receipt = fetch(store, stamp)
    valid(receipt["state"] == "review_only" and receipt["shelf"] == SHELF
          and receipt["model"] == MODEL and receipt["code"] == program(oc), "wrong_source")
    linked = linked_reading(oc, store, receipt, check)
    items, access, current = shelf(check)
    index = verify_generation_index(g)
    scope = {i["edition"]:i["revision"] for i in items}
    vocab = lexicon(store)
    identity = dict(scope=scope, vocabulary=vocab.fingerprint, units=stamp,
                    generation=str(g.pk), index=index, code=code())
    def stable():
        current()
        valid(desk.last(BASE/STATUS)["checkpoint"] == stamp and verify_generation_index(g) == index,
              "stale_source")
    stable()
    return receipt, linked, items, access, vocab, identity, stable


def origins(check, store, receipt, linked, items, access, vocab, stable):
    from catalog.services.retrieval import ordered_compilation as oc, ordered_recall as rr, reading_routes as routes
    known = {r["term"] for r in vocab.entries.values() if r["kind"] not in ("person","work")}
    source, snapshot, _ = linked
    seeds, paths = [], {}
    def load(handle, signature):
        data = store.get(handle)
        valid(data is not None and key(data) == signature, "changed_answer")
        return data
    for item in items:
        ed = item["edition"]
        if ed not in receipt["books"]:
            continue
        stable()
        book, plan = volume(item, access, store, check, stable)
        queue, atlas, ledger = inventory(oc, store, source, snapshot, item)
        entry = receipt["books"][ed]
        records, view = oc.replay(book, plan, atlas, queue, ledger, entry, load, check)
        valid(summary(records, view) == entry["counts"] and
              all(entry[k] == v for k, v in independent(view, records).items()), "changed_binding")
        seed = rr.origins(book, view, known, check)
        new = routes.source_paths(book, records, view)
        valid(not new.keys() & paths.keys(), "repeated")
        seeds.append(seed)
        paths.update(new)
    valid(len({k[0] for k in paths}) == receipt["counts"]["proposals"], "lost_source")
    return seeds, paths


def build(check, store, args):
    from catalog.services.retrieval import ordered_recall as rr, reading_routes as routes
    start = monotonic()
    valid(Path(args.file).name == args.file and args.file.startswith("ordered-units-check-"), "path")
    witness = locked(BASE/args.file, args.seal)
    receipt, linked, items, access, vocab, identity, stable = authority(check, store, witness["snapshot"])
    valid(witness["state"] == "review_only" and witness["terms"] == identity["vocabulary"] and
          witness["books"].keys() == identity["scope"].keys() and
          witness["codes"] == [sha(Path(m.__file__)) for m in (rr,rr.links,rr.links.ar)], "wrong_baseline")
    seeds, paths = origins(check, store, receipt, linked, items, access, vocab, stable)
    print("origins",len(seeds),"bindings",len(paths),flush=True)
    by_ed = defaultdict(list)
    for path in paths.values():
        by_ed[path["source"]["edition"]].append(path)
    found, docs, counts = {}, set(), Counter()
    signature = key([identity,args.seal])
    def compute(item):
        ed = item["edition"]
        book, _ = volume(item, access, store, check, stable)
        rows, _, graph = rr.trace(seeds, book, check)
        valid(key(rows) == witness["books"][ed], "changed_cross_reference")
        selected = by_ed[ed] + list(routes.comparisons(book, rows, graph, paths))
        proofs = [row.get("target", row["source"]) for row in selected]
        anchors = current_windows(book, item, proofs, access, check) if proofs else {}
        return routes.compile_volume(book, selected, anchors, identity["generation"], check)
    for n,item in enumerate(items, 1):
        stable()
        ed = item["edition"]
        handle = key(["reading-routes", signature, ed])
        data = store.step("reading-routes", handle, lambda:compute(item), stable)
        valid(data["version"] == routes.VERSION and data["generation"] == identity["generation"]
              and data["edition"] == ed and data["revision"] == item["revision"]
              and not (docs & data["documents"].keys()), "wrong_edition")
        docs.update(data["documents"])
        found[ed] = [handle, key(data)]
        counts.update(volumes=1, positions=len(data["positions"]), docs=len(data["documents"]),
                      paths=len(data["paths"]), linked=sum(bool(p["edge"]) for p in data["paths"]),
                      splits=sum(not row["whole"] for row in data["positions"].values()),
                      unavailable=len(data["unavailable"]), covered=int(bool(data["positions"])))
        if n%4 == 0:
            print("through", n, "positions", counts["positions"], "elapsed",round(monotonic()-start,2),flush=True)
            sleep(.3)
    stable()
    valid(len(found) == len(items) == 58 and lexicon(store).fingerprint == vocab.fingerprint
          and code() == identity["code"], "drift")
    report = dict(state="private_diagnostic", identity=identity, baseline=args.seal, entries=found,
                  counts=dict(counts))
    stamp = key(report)
    store.put(stamp,report)
    valid(fetch(store,stamp) == report, "lost_index")
    print("map",stamp,dict(counts),"elapsed",round(monotonic()-start,2),flush=True)


def load_routes(check, store, stamp):
    report = fetch(store,stamp)
    valid(report["state"] == "private_diagnostic", "wrong_index")
    _, _, items, access, _, identity, stable = authority(check, store, report["identity"]["units"])
    valid(identity == report["identity"] and report["entries"].keys() == identity["scope"].keys(), "drift")
    def volumes(scope):
        valid(scope.items() <= identity["scope"].items(), "wrong_scope")
        for ed in sorted(scope):
            check()
            handle, digest = report["entries"][ed]
            data = store.get(handle)
            valid(key(data) == digest and data["edition"] == ed and data["revision"] == scope[ed], "modified")
            yield data
    return volumes, identity, items, access, stable


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("file")
    cli.add_argument("seal")
    args = cli.parse_args()
    safe(lambda:guarded("reading-routes", lambda check,store:build(check,store,args)))

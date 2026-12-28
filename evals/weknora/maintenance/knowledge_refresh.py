"""Guarded, read-only incremental projection control. No question or model access.

Run inside contexts.session.protected while holding the scheduler's session lock.
The previous bound round warms a single window. Compare the next round to its
frozen knowledge receipt and a fresh, unmodified assembly of the same edition set.
"""
from collections import Counter
from pathlib import Path
from resource import getrusage, RUSAGE_SELF
from time import monotonic, sleep

from books import knowledge as k, reading_loop as loop
from d2_discourse_plan import key, valid, sha
from maintenance import reading_costs, reading_sizes


def rounds(check, store, start, anchor):
    journal = loop.Journal(store, start)
    fetch = journal.fetch
    valid(journal.state["stage"] == "ready" and journal.state["rounds"] >= 2
          and journal.pointer["checkpoint"] == anchor, "wrong_checkpoint")
    pointers = []
    reading_costs.scan(loop.BASE / journal.name, check, pointers.append)
    logs = reading_costs.windows(pointers, start, anchor, fetch, check)
    valid(len(logs) == journal.state["rounds"], "wrong_rounds")
    before, after = fetch(logs[-1]["plan"]), fetch(journal.state["plan"])
    for plan in (before, after):
        loop.validate_plan(plan)
    reading_sizes.extend_scope(fetch, fetch(before["source"]), fetch(after["source"]), check)

    def same():
        check()
        valid(loop.desk.last(loop.BASE / journal.name) == journal.pointer
              and loop.current_heads() == loop.heads(after), "advanced")

    same()
    return before, after, same


def local_parts(items, access, receipt, identity, initial, watch, current, cache, inspect_book=None):
    """One current-stage equivalent of books.knowledge.assemble, no historical overlays."""
    import chapter_thread_desk as app
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.research import book_knowledge as bk
    changed, links, pages = {}, {}, []
    with cache.batch(receipt["books"], current) as recover:
        for n, item in enumerate(items, 1):
            watch()
            ed = item["edition"]
            data = app.artifact(receipt["books"][ed])
            route, = initial({ed: identity["scope"][ed]})
            entry = data["entry"]
            valid(data["edition"] == ed and data["ordinal"] == n
                  and route["snapshot"] == entry["snapshot"], "changed_book")
            if not entry["bindings"]:
                valid(not data["summary"]["counts"]["drafts"]
                      and all(p["edge"] for p in route["paths"]), "lost_draft")
                continue
            book = app.authorized_volume(item, access, watch)
            with recover(book, data, app.artifact, watch) as (records, queue, view):
                title = ""
                if item["access"] == "public":
                    snap = source_queryset("edition", ["public"]).filter(
                        pk=ed, work_id=item["work"], active_catalog_revision__document_revision_id=item["rev"],
                        active_catalog_revision__reader_asset_id=item["asset"]
                    ).values_list("active_catalog_revision__snapshot", flat=True).get()
                    title = snap["work"]["title"]

                def windows(proofs):
                    return k.current_windows(book, item, proofs, access, watch)

                route, local, drafts = bk.project(book, records, view, queue, data["summary"], route,
                                                   identity["generation"], windows, title, watch)
                valid(not links.keys() & local.keys(), "duplicate_units")
                changed[ed] = route
                links.update(local)
                pages.extend(drafts)
                if inspect_book:
                    current()
                    inspect_book(n, book, records, local.keys())
            del book, records, view, queue
            sleep(.25)
    return changed, links, pages


def run(check, store, start, anchor):
    import chapter_thread_desk as app
    from catalog.services.research import book_knowledge as bk, book_compilation as bc
    from catalog.services.research.knowledge_refresh import ReplayWindow
    from catalog.services.retrieval.route_search import ReadingGuide
    watch, budget = k.limited(store, check)
    before, after, same = rounds(watch, store, start, anchor)
    items, access, _, _, preview, edits, withdrawn, fresh = k.sources(watch)
    _, identity, known, perms, stable = k.load_routes(watch, store, k.CATALOGUE)
    seed = app.artifact(k.ROUTES)
    scope = identity["scope"]
    valid(len(items) == 58 and items == known and access == perms and seed["identity"] == identity
          and seed["preview"] == preview and seed["baseline"] == k.CATALOGUE
          and seed["entries"].keys() == scope.keys(), "wrong_shelf")
    public = {tuple(i[k] for k in ("edition", "asset", "rev")) for i in items if i["access"] == "public"}

    def current():
        same()
        fresh()
        stable()

    def initial(wanted):
        valid(wanted.items() <= scope.items(), "wrong_scope")
        for ed in sorted(wanted):
            watch()
            row = app.artifact(*seed["entries"][ed])
            valid(row["edition"] == ed and row["revision"] == wanted[ed], "wrong_route")
            yield row

    def rebuild(label, plan, cache):
        current()
        receipt = app.artifact(plan["source"])
        expected = app.artifact(plan["knowledge"])
        origin = receipt["origin"]
        valid(origin["code"] == bc.signature() and origin["preview"] == preview
              and origin["edits"] == key(edits) and receipt["books"].keys() == scope.keys()
              and expected["state"] == "private_only" and expected["source"] == plan["source"]
              and expected["code"] == [sha(Path(f)) for f in (k.__file__, bk.__file__)], "stale_receipt")
        print("begin", label, flush=True)
        started = monotonic()
        if cache is None:
            (parts,) = k.assemble(items, access, receipt, [], identity, initial, watch, current)
            hits = misses = used = 0
        else:
            hits, misses = cache.hits, cache.misses
            parts = local_parts(items, access, receipt, identity, initial, watch, current, cache)
            hits, misses, used = cache.hits - hits, cache.misses - misses, cache.used
        assembled = monotonic()
        changed, links, pages = parts

        def read(wanted):
            yield from initial({ed:v for ed,v in wanted.items() if ed not in changed})
            for ed in sorted(changed):
                watch()
                yield changed[ed]

        stats = Counter(editions=len(items))
        index = ReadingGuide(read, scope, identity["generation"], watch)
        verified, retired = k.evidence(items, index, access, watch, current, budget, stats)
        valid(withdrawn <= retired and len(edits) == stats["adoptions"]
              and len(links) == receipt["counts"]["drafts"], "stale_evidence")
        graph = bk.BookKnowledge(index, links, pages, public, lambda: (plan["source"], retired), watch)
        live = k.check_links(graph, verified, watch)
        stats.update(drafts=len(links), chapters=len(graph.chapters), sheets=len(pages),
                     active=len(live["units"]), local_only=len(links)-len(graph.task.targets),
                     public_source=len(graph.task.targets), citations=sum(map(len, graph.backlinks.values())),
                     excerpts=len(graph.backlinks))
        stats.update({name:len(rows) for name,rows in graph.review().items()})
        valid(live == expected["result"] and dict(stats) == expected["counts"], "knowledge_mismatch")
        current()
        elapsed = monotonic() - started
        print(label, dict(hits=hits, misses=misses, bytes=used, assembly=round(assembled-started, 3),
                          elapsed=round(elapsed, 3), rss_mib=round(getrusage(RUSAGE_SELF).ru_maxrss/2**20),
                          units=len(live["units"]), pages=len(live["pages"]), citations=stats["citations"],
                          positions=stats["positions"], segments=stats["segments"], edits=len(edits)), flush=True)
        return live, key([changed, sorted((uid, vars(link)) for uid, link in links.items()),
                          [page.render() for page in pages]])

    cache = ReplayWindow()
    try:
        old, _ = rebuild("previous", before, cache)
        result = rebuild("increment", after, cache)
    finally:
        cache.clear()
    control = rebuild("full", after, None)
    valid(control == result, "different_projection")
    current()
    print("same", {k:{a:len(b) for a,b in changes.items()}
                   for k,changes in bk.delta(old, result[0]).items()}, flush=True)

"""Connect authorized whole-book receipts to local reading paths and Wiki drafts.

Rebuild in memory. No writes to service databases, native Wiki, or trial inputs.
Only the current branch can advance the independent, text-free receipt.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from corrections.linked_replay import evidence
from d2_companion import CATALOGUE, load_routes
from d2_discourse_plan import guarded, safe, key, sha, valid
from d2_excerpt_windows import current_windows
from d2_ordered_wiki import sources
from d2_scholar_trial import limited, ROUTES
from d2_work import BASE, desk


def reopen(item, access, data, watch):
    import chapter_thread_desk as app
    from catalog.services.discovery_sources import source_queryset
    from catalog.services.research import book_compilation as bc, compilation_receipts as journal
    entry = data["entry"]
    book = app.authorized_volume(item, access, watch)
    queue = app.artifact(data["queue"])
    ledger = app.artifact(entry["ledger"])
    fetch = journal.bound(app.artifact, ledger, entry)
    records, _, summary = bc.replay(book, book.plan(watch,780), app.artifact(queue["atlas"]),
        queue, app.artifact(data["legacy"]), ledger, entry, fetch, watch)
    valid(summary == data["summary"] and item["access"] == book.source["access"], "different_book")
    title = ""
    if item["access"] == "public":
        published = source_queryset("edition",["public"]).filter(pk=item["edition"],work_id=item["work"],
            active_catalog_revision__document_revision_id=item["rev"],
            active_catalog_revision__reader_asset_id=item["asset"]).values_list(
                "active_catalog_revision__snapshot",flat=True).get()
        title = published["work"]["title"]
    return book, records, queue, title


def subset(book, records, entry):
    from catalog.services.research import book_compilation as bc
    wanted = [row[-1] for row in entry["bindings"]]
    keys = set(wanted)
    group = [r for r in records if r["id"] in keys]
    view = bc.oc.project(book,group)
    valid([r["id"] for r in group] == wanted and book.snapshot == entry["snapshot"] and
          key(view.dependency_map()) == entry["graph"], "wrong_graph")
    return group, view


def assemble(items, access, receipt, stages, identity, initial, watch, current, *, inspect_book=None):
    """Replay earlier stages only when requested. No help from later proposals or test questions."""
    import chapter_thread_desk as app
    from catalog.services.research import book_knowledge as bk
    scope = identity["scope"]
    generation = identity["generation"]
    parts = [({}, {}, []) for _ in range(len(stages)+1)]
    for n, item in enumerate(items, 1):
        watch()
        ed = item["edition"]
        data = app.artifact(receipt["books"][ed])
        valid(data["edition"] == ed and data["ordinal"] == n, "different_edition")
        route, = initial({ed:scope[ed]})
        valid(route["snapshot"] == data["entry"]["snapshot"], "wrong_volume")
        if not data["entry"]["bindings"]:
            valid(not data["summary"]["counts"]["drafts"] and not any(not p["edge"] for p in route["paths"]),
                  "missing_draft")
            continue
        current()
        book, records, queue, title = reopen(item, access, data, watch)

        def windows(proofs):
            return current_windows(book, item, proofs, access, watch)

        entries = [stage[2]["books"].get(ed) for stage in stages] + [data["entry"]]
        for entry, (changed, links, pages) in zip(entries, parts, strict=True):
            if entry is None:
                valid(not any(not p["edge"] for p in route["paths"]), "lost_volume")
                continue
            group, view = subset(book, records, entry)
            route, local, drafts = bk.project(book, group, view, queue, data["summary"],
                                              route, generation, windows, title, watch)
            valid(not links.keys() & local.keys(), "duplicate_units")
            changed[ed] = route
            links.update(local)
            pages.extend(drafts)
        if inspect_book is not None:
            current()
            inspect_book(n, book, records, local.keys())
        del book, records, view, queue
        current()
        print("rebound edition", n, flush=True)
        sleep(.25)
    return parts


def check_links(graph, verified, watch):
    """Every visible link must go both ways. Pending checks have no links."""
    def witness(page):
        return (not page.publication_eligible and not page.retrieval_eligible and
                set(page.originals) <= verified and
                all(a in verified and b in verified for _,a,b in page.comparisons))
    graph.task.sync()
    pending = set(graph.task.readings.pending)
    while pending:
        batch = graph.task.refresh(witness, watch, limit=4)
        valid(batch and set(batch) <= pending, "stuck")
        pending.difference_update(batch)
    snapshot = graph.snapshot()
    active = snapshot["units"].keys()
    chapters = set()
    for chapter in graph.chapters:
        rows = graph.lookup(chapter=chapter)
        for _, link, page in rows:
            valid((link.edition,link.root) == chapter and page.unit not in chapters, "chapter_mismatch")
            chapters.add(page.unit)
    valid(chapters == active, "lost_chapter")
    actual = {(p.unit,pid,role) for pid in graph.backlinks for role,_,p in graph.lookup(excerpt=pid)}
    expected = {(uid,pid,role) for uid in active for pid,role in graph.links[uid].evidence}
    valid(actual == expected, "lost_backlinks")
    return snapshot


def run(check, store, history, *, inspect_book=None, expected=None):
    """The optional layout consumer shares one authorized pass, never a saved authentication."""
    valid(inspect_book is None or (expected and not history), "unbound_consumer")
    import ordered_desk as ordered
    import chapter_thread_desk as app
    from catalog.services.research import book_compilation as bc, book_knowledge as bk
    from catalog.services.retrieval.route_search import ReadingGuide
    watch, budget = limited(store, check)
    items,access,_,stages,preview,edits,withdrawn,fresh = sources(watch)
    original,identity,known,perms,stable = load_routes(watch,store,CATALOGUE)
    seed = app.artifact(ROUTES)
    head, receipt = ordered.compilation(ordered.latest())
    last = desk.last(BASE/bk.STATUS)
    if expected is not None:
        valid((head, last)==expected, "different_heads")
    origin = receipt["origin"]
    scope = identity["scope"]
    valid(len(items)==58 and items==known and access==perms and origin["edits"]==key(edits) and
          origin["preview"]==preview==seed["preview"] and seed["identity"]==identity and
          seed["baseline"]==CATALOGUE and seed["entries"].keys()==scope.keys(), "changed_scope")

    def current():
        watch()
        fresh()
        stable()
        valid(desk.last(BASE/bc.STATUS)==head and desk.last(BASE/bk.STATUS)==last, "moved")

    def initial(wanted):
        valid(wanted.items() <= scope.items(), "scope")
        if history:
            yield from original(wanted)
        else:
            for ed in sorted(wanted):
                watch()
                row = app.artifact(*seed["entries"][ed])
                valid(row["edition"]==ed, "wrong_edition")
                yield row

    current()
    previous = stages[:2] if history else []
    parts = assemble(items, access, receipt, previous, identity, initial, watch, current,
                     inspect_book=inspect_book)
    expected = [stage[2]["counts"]["proposals"] for stage in previous]+[receipt["counts"]["drafts"]]
    public = {tuple(i[k] for k in ("edition","asset","rev")) for i in items if i["access"]=="public"}
    def guide(changed):
        def read(wanted):
            yield from initial({ed:v for ed,v in wanted.items() if ed not in changed})
            for ed in sorted(changed):
                watch()
                yield changed[ed]
        return ReadingGuide(read, scope, identity["generation"], watch)

    stats = Counter(editions=len(items))
    final = guide(parts[-1][0])
    verified, retired = evidence(items,final,access,watch,current,budget,stats)
    verified_counts = {name:value for name,value in stats.items() if name!="editions"}
    valid(withdrawn <= retired and len(edits)==stats["adoptions"], "wrong_corrections")
    state = [head["checkpoint"], retired]
    prior = None
    for (changed,links,pages), count in zip(parts,expected,strict=True):
        current()
        index = final if changed is parts[-1][0] else guide(changed)
        valid(len(links)==count and index.positions.items() <= final.positions.items(), "lost_position")
        graph = bk.BookKnowledge(index,links,pages,public,lambda:tuple(state),watch)
        live = check_links(graph, verified, watch)
        if prior is not None:
            diff = bk.delta(prior,live)
            valid(not diff["units"]["removed"] and not diff["units"]["changed"], "changed_old_draft")
            print("new units",len(diff["units"]["added"]), "page changes",
                  {k:len(v) for k,v in diff["pages"].items()},flush=True)
        print("drafts",count,"active",len(live["units"]),"pages",len(pages),flush=True)
        prior = live

    stats.update(drafts=len(links), chapters=len(graph.chapters), sheets=len(pages),
                 active=len(live["units"]), local_only=len(links)-len(graph.task.targets),
                 public_source=len(graph.task.targets), citations=sum(map(len,graph.backlinks.values())),
                 excerpts=len(graph.backlinks))
    review = graph.review()
    stats.update({k:len(v) for k,v in review.items()})
    if history:
        # Exercise a hold in memory only. A restored item cannot reappear before rechecking.
        shared = {k:[u for u,_ in rows if u in graph.task.targets and u in live["units"]]
                  for k,rows in graph.backlinks.items()}
        dep = min(shared, key=lambda k:(-len(shared[k]),k))
        valid(len(shared[dep])>1, "need_shared_source")
        state[:] = ["test_hold", retired | {dep}]
        valid(not graph.lookup(excerpt=dep), "stale_link")
        held = check_links(graph, verified, watch)
        impact = bk.delta(live,held)
        affected = set(impact["units"]["removed"])
        valid(set(shared[dep]) <= affected and len(affected)<len(links)
              and set(impact["pages"]["changed"])=={graph.task.targets[u] for u in affected
                                                      if u in graph.task.targets}, "missed_hold")
        valid(dep not in graph.review()["shared"], "held_review")
        state[:] = [head["checkpoint"], retired]
        valid(not graph.lookup(excerpt=dep) and check_links(graph,verified,watch)==live, "bad_restore")
        valid(graph.review() == review, "review_not_restored")
        print("in-memory hold",len(affected),"changed pages",len(impact["pages"]["changed"]),flush=True)

    current()
    report = dict(version=bk.VERSION,source=head["checkpoint"],result=live,counts=dict(stats),
                  code=[sha(Path(m)) for m in (__file__,bk.__file__)],state="private_only")
    stamp = key(report)
    if last:
        old = app.artifact(last["checkpoint"])
        valid(old["state"]=="private_only" and old["counts"]==last["counts"], "wrong_prior")
        old_source = app.artifact(old["source"])
        valid(old_source["origin"]==origin and all(
            {r[-1] for r in app.artifact(old_source["books"][ed])["entry"]["bindings"]} <=
            {r[-1] for r in app.artifact(receipt["books"][ed])["entry"]["bindings"]}
            for ed in scope), "non_monotonic_branch")
        diff = bk.delta(old["result"], live)
        print("since last", {k:{q:len(rows) for q,rows in d.items()} for k,d in diff.items()},flush=True)
    current()
    store.put(stamp,report)
    valid(app.artifact(stamp)==report,"lost_checkpoint")
    current()
    if last.get("checkpoint") != stamp:
        desk.append(BASE,bk.STATUS,dict(checkpoint=stamp,state=report["state"],counts=dict(stats)))
    store.event(bk.VERSION,stamp,"verified",history=history,counts=dict(stats))
    print("knowledge",stamp,dict(stats),flush=True)
    if inspect_book is not None:
        # Mutable state belongs only to the following in-memory withdrawal exercise.
        return (stamp, live, graph, final, verified, state, verified_counts, links, pages, public)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("--history",action="store_true")
    args = cli.parse_args()
    safe(lambda:guarded("book-knowledge",lambda check,store:run(check,store,args.history)))

"""Apply source-layout holds to the entire authorized draft network. No native delivery or publication."""
from collections import Counter
from pathlib import Path

from books import knowledge as k
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, valid, key, sha
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def programs():
    from catalog.services.research import book_review, packet_layout, scan_queue, scan_dependencies
    return [sha(Path(m)) for m in (__file__, scan_queue.__file__, k.__file__,
            scan_dependencies.__file__, packet_layout.__file__, packet_layout.scan_layout.__file__,
            book_review.__file__)]


def semantic(report):
    return {k:v for k,v in report.items() if k not in ("code","incremental")}


def run(check, store, *, incremental=True, compare=None, reconcile=False):
    valid(not reconcile or (incremental and not compare), "ambiguous_pass")
    import ordered_desk as ui
    from catalog.services.research import book_review, book_knowledge as bk, scan_queue as queue
    from catalog.services.retrieval.route_search import ReadingGuide
    from catalog.services.research import scan_dependencies as policy
    from catalog.services.research.packet_layout import PacketChecks
    exposure = policy.Dependencies()
    prior = desk.last(BASE/policy.STATUS)
    code = programs()
    watch, budget = limited(store, check)
    items, access, _, _, preview, events, withdrawn, fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/bk.STATUS)
    if not reconcile:
        report = ui.artifact(head["checkpoint"])
        active = book_review.active(source, head, report)
    index = ui.artifact(queue.INDEX)
    valid(receipt["origin"]["preview"] == index["preview"] == preview and len(items) == 58
          and receipt["origin"]["edits"] == index["changes"] == key(events)
          and index["catalog"] == key(items), "changed_catalog")
    _, identity, known, perms, stable = k.load_routes(watch, store, k.CATALOGUE)
    seed = ui.artifact(k.ROUTES)
    valid(items == known and access == perms and seed["identity"] == identity
          and seed["preview"] == preview and seed["baseline"] == k.CATALOGUE, "different_routes")

    def current():
        watch()
        fresh()
        stable()
        valid(desk.last(BASE/bk.STATUS) == head and ui.compilation(ui.latest())[0] == source, "changed_head")

    def initial(wanted):
        valid(wanted.items() <= identity["scope"].items(), "scope")
        for ed in sorted(wanted):
            watch()
            yield ui.artifact(*seed["entries"][ed])

    current()
    previous = {}
    if incremental and prior:
        old = ui.artifact(prior["checkpoint"])
        valid(old["source"] == prior["source"] and old["knowledge"] == prior["knowledge"]
              and old["publication"] is False and old["academic_review"] is None, "different_prior")
        if old["code"] == code and old["index"] == queue.INDEX and old["version"] == policy.VERSION:
            previous = old["incremental"]
    rule = key([code, queue.INDEX, receipt["origin"], identity, index["catalog"]])
    packets = PacketChecks(rule, previous, ui.artifact, store.put)
    cases, stats, by_ed, seen = {}, Counter(), {}, set()

    def inspect(n, book, records, units):
        current()
        ed = items[n-1]["edition"]
        valid(book.source["edition"] == ed, "wrong_edition")
        review = book_review.EditionReview(book, records, units, watch)
        if incremental:
            used = {s["page_id"] for r in records for ref in r["context"] for s in ref["segments"]}
            pages = queue.current(book, ui.artifact, watch, referenced=used)
            findings = packets.assess(review, records, pages, watch)
        else:
            findings, pages = queue.evidence(review, records, ui.artifact, watch)
        valid(not pages.keys() & withdrawn and not cases.keys() & findings.keys(), "withdrawn")
        exposure.include(review, records, pages, findings, watch)
        seen.update(review.entries)
        for mid, row in findings.items():
            uses = row["uses"]
            stats.update(flagged=int(row["flagged"]), additional=int(not row["flagged"]),
                         affected_sentences=int(bool(uses)), selected=len(uses),
                         selected_in_area=sum(bool(u[-1]) for u in uses),
                         direct=sum(u[1] == "supports" for u in uses))
            stats.update(reason for pid, reason in row["alerts"])
        by_ed[ed] = sorted(findings)
        cases.update(findings)
        print("edition", n, "lines", len(findings), "units", len(queue.blocked(findings)), flush=True)
        current()

    if reconcile:
        # The producer publishes only its own verified knowledge receipt. A failure after
        # this point leaves the layout stale and forces reconciliation before inference.
        stamp, baseline, graph, guide, verified, state, counts, links, sheets, public = k.run(
            check, store, False, inspect_book=inspect, expected=(source, head))
        head = desk.last(BASE/bk.STATUS)
        valid(head["checkpoint"]==stamp and state[0]==source["checkpoint"], "changed_projection")
        current()
        report = ui.artifact(stamp)
        active = book_review.active(source, head, report)
        retired = state[1]
        stats.update(counts)
        valid(withdrawn <= retired and len(events)==stats["adoptions"], "history_changed")
    else:
        # Independent control. No graph, source cursor or verified set is taken from the producer.
        for n, item in enumerate(items, 1):
            watch()
            ed = item["edition"]
            part = ui.artifact(receipt["books"][ed])
            valid(part["edition"] == ed and part["ordinal"] == n, "wrong_edition")
            if part["entry"]["bindings"]:
                current()
                book, records, _, _ = k.reopen(item, access, part, watch)
                inspect(n, book, records, active)
                del book, records
        (changed, links, sheets), = k.assemble(items, access, receipt, [], identity, initial, watch, current)

        def read(wanted):
            for row in initial({ed:v for ed, v in wanted.items() if ed not in changed}):
                part = ui.artifact(receipt["books"][row["edition"]])
                valid(row["snapshot"] == part["entry"]["snapshot"] and not part["entry"]["bindings"]
                      and not part["summary"]["counts"]["drafts"] and not any(not p["edge"] for p in row["paths"]),
                      "missing_draft")
                yield row
            for ed in sorted(changed):
                watch()
                yield changed[ed]

        guide = ReadingGuide(read, identity["scope"], identity["generation"], watch)
        verified, retired = k.evidence(items, guide, access, watch, current, budget, stats)
        public = {tuple(item[k] for k in ("edition","asset","rev")) for item in items if item["access"] == "public"}
        valid(withdrawn <= retired and len(events) == stats["adoptions"], "history_changed")
        state = [source["checkpoint"], retired]
        graph = bk.BookKnowledge(guide, links, sheets, public, lambda:tuple(state), watch)
        baseline = k.check_links(graph, verified, watch)
    valid(baseline == report["result"] and seen == active, "different_knowledge")
    current()
    if incremental:
        print("packet checks", dict(packets.counts), flush=True)
    holds = queue.blocked(cases)
    initial_flags = queue.blocked({mid:r for mid,r in cases.items() if r["flagged"]})
    direct = {uid for case in cases.values() for uid,role,_,_ in case["uses"] if role == "supports"}
    area = {uid for case in cases.values() for uid,_,_,flags in case["uses"] if flags}
    state[:] = [key([source["checkpoint"], queue.INDEX]), retired | holds]
    graph.task.sync()
    valid(not holds & graph.task.readings.pages.keys(), "stale_pages")
    held = k.check_links(graph, verified, watch)
    delta = bk.delta(baseline, held)
    valid(set(delta["units"]["removed"]) == holds and not delta["units"]["changed"]
          and not delta["units"]["added"] and set(delta["pages"]["changed"]) ==
          {graph.task.targets[u] for u in holds if u in graph.task.targets}, "wrong_impact")
    affected = graph.task.readings.index.impact(holds)
    valid(all(graph.task.readings.index.by_unit[u] <= affected.routes for u in holds), "open_routes")
    for uid in holds:
        for pid, role in links[uid].evidence:
            valid(not any(p.unit == uid for _, _, p in graph.lookup(excerpt=pid)), "open_link")
    stats.update(withheld=len(holds), direct_units=len(direct), selected_units=len(area),
                 additional_units=len(holds-initial_flags), model_only=len(initial_flags),
                 unchanged=len(held["units"]), changed_sheets=len(delta["pages"]["changed"]),
                 graph_routes=len(affected.routes), comparisons=len(affected.blocks - holds))
    # Simulated restart without touching the original machine receipts.
    cold = bk.BookKnowledge(guide, links, sheets, public, lambda:tuple(state), watch)
    valid(k.check_links(cold, verified, watch) == held, "restart_mismatch")
    state[:] = [key(["restore", source["checkpoint"]]), retired]
    graph.task.sync()
    valid(holds <= graph.task.readings.pending and not holds & graph.task.readings.pages.keys(), "early_restore")
    valid(k.check_links(graph, verified, watch) == baseline, "restore_failed")
    current()
    links_by_source = exposure.trace(graph, active)
    changed = exposure.affected(exposure.concerns)
    valid(holds <= changed, "missing_direct")
    before = policy.render(graph, active, watch)
    # This second, deliberately distinct exercise models a source under dispute.
    # The same text may have informed an interpretation without being selected as proof.
    state[:] = [key(["disputed",source["checkpoint"],queue.INDEX]), retired | exposure.concerns]
    graph.task.sync()
    valid(not changed & graph.task.readings.pages.keys(), "indirect_leak")
    disputed = k.check_links(graph, verified, watch)
    diff = bk.delta(baseline, disputed)
    valid(set(diff["units"]["removed"]) == changed and not diff["units"]["added"]
          and not diff["units"]["changed"] and set(diff["pages"]["changed"]) ==
          {graph.task.targets[u] for u in changed if u in graph.task.targets}, "bad_context_diff")
    preview_view = policy.render(graph, active-changed, watch)
    stats.update(context_only=len(changed-holds), contexts=len(changed), inputs=len(exposure.concerns),
                 disputed_sheets=len(diff["pages"]["changed"]), private_sheets=len(preview_view["sheets"]),
                 remaining=len(active-changed), before_routes=before["routes"], after_routes=preview_view["routes"],
                 before_locations=before["positions"], after_locations=preview_view["positions"])
    state[:] = [key(["rechecked",source["checkpoint"]]), retired]
    graph.task.sync()
    valid(changed <= graph.task.readings.pending and not changed & graph.task.readings.pages.keys(),
          "unverified_context")
    valid(k.check_links(graph, verified, watch) == baseline and policy.render(graph, active, watch) == before,
          "context_restore")
    current()
    payload = dict(protocol=queue.VERSION, index=queue.INDEX, source=source["checkpoint"],
                   knowledge=head["checkpoint"], by_edition=by_ed, holds=sorted(holds),
                   cases={mid:key(r) for mid,r in cases.items()}, withheld=held,
                   contexts=links_by_source, disputed=disputed, preview=preview_view, complete=before,
                   version=policy.VERSION, counts=dict(stats),
                   code=code, incremental=packets.pointers,
                   publication=False, academic_review=None)
    valid(code == programs() and desk.last(BASE/policy.STATUS) == prior, "changed_program_or_head")
    if compare:
        valid(semantic(payload) == semantic(ui.artifact(compare)), "different_projection")
    if not incremental:
        valid(prior and semantic(payload) == semantic(ui.artifact(prior["checkpoint"])), "different_reference")
        print("full replay matched", key(semantic(payload)), flush=True)
        return
    uid = key(payload)
    store.put(uid, payload)
    valid(store.get(uid) == payload, "lost_report")
    current()
    last = desk.last(BASE/policy.STATUS)
    if not last or last.get("checkpoint") != uid:
        desk.append(BASE, policy.STATUS, dict(checkpoint=uid, source=source["checkpoint"],
                    knowledge=head["checkpoint"], state="private_layout_trial"))
    store.event("layout-packets", uid, "checked", **dict(packets.counts))
    print(uid, dict(stats), flush=True)


if __name__ == "__main__":
    from argparse import ArgumentParser
    cli = ArgumentParser()
    cli.add_argument("--reference", action="store_true", help="Compare a full replay with the current result")
    cli.add_argument("--compare", help="Require equivalent output before advancing the layout journal")
    args = cli.parse_args()
    safe(lambda:protected("layout-impact", False, lambda check, store:run(
        check, store, incremental=not args.reference, compare=args.compare)))

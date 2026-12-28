"""Exercise one sentence hold and release on the existing private Standard machine draft.

The event is an isolation drill, never a correction to the catalogue. No page creation,
deletion, promotion, permission changes, arbitrary target, or model calls.
"""
from argparse import ArgumentParser
from pathlib import Path
import time
from unittest.mock import patch

from books import worksheet_cycle as cycle
from contexts.session import protected, safe
from corrections.restart import Journal
from d2_bound_service import BASE, FOLDER, ROOT, Pilot, active, check, desk, log, mac_level, read, sha
from d2_discourse_plan import key
from d2_ordered_native import WIKI_BUILD, WIKI_SHA, adopted, write_series

DRILL = "隔离演练：暂缓使用一处依据，包括仅用作上下文的条目。原书没有变动。"


class Continuation:
    """The first four receipts are read-only. Never replay or copy their mutations."""
    def __init__(self, previous, following):
        self.previous = previous
        self.following = following

    def path(self, n, kind):
        check(type(n) is int and 1 <= n <= 7, "unexpected_path")
        return (self.previous if n <= 4 else self.following).path(n, kind)

    def read(self, n, kind):
        check(type(n) is int and 1 <= n <= 7, "unexpected_read")
        return (self.previous if n <= 4 else self.following).read(n, kind)

    def put(self, n, kind, value):
        check(type(n) is int and n in (5, 6), "outside_extension")
        self.following.put(n, kind, value)


def prefix(kb, pages, journal):
    from catalog.services.academic_reading import digest
    check(len(pages) == 6 and pages[3] == pages[5] and DRILL in pages[4]["draft"]["content"]
          and cycle.reconcile(kb, pages[:4], journal.previous) == 4, "wrong_basis")
    spec = pages[0]["spec"]
    page = journal.read(4, "verified")["page"]
    head = journal.read(4, "verified")["projection"]
    confirmed = 4
    for i, p in enumerate(pages[4:], 5):
        draft = p["draft"]
        body, deps = draft["content"], draft["dependencies"]
        check(spec == p["spec"] and spec["status"] == draft["status"] == "draft"
              and draft["publication_eligible"] is draft["retrieval_eligible"] is False
              and body and draft["revision"] == digest([body, deps]), "not_draft")
        if i == 5:
            old = pages[3]["draft"]["dependencies"]
            kept = dict(deps)
            check(0 < len(kept) == len(deps) < len(old)
                  and deps == [row for row in old if row[0] in kept], "unexpected_change")
        proof = digest(deps)
        head = digest([head, i, digest(body), proof])
        expected = dict(version=i, projection=head, proof=proof, page=page)
        intent, ack = journal.read(i, "intent"), journal.read(i, "verified")
        check(intent is None or (confirmed == i-1 and intent == expected), "wrong_extension")
        if ack is not None:
            check(ack == intent, "unconfirmed")
            confirmed = i
    check(all(journal.read(7, k) is None for k in ("intent","verified")), "later_version")
    return confirmed


def transitions(graph, state, verified, baseline, bound, usage, existing, guard):
    """The local draft, graph, search aids and native subset must agree at every stage."""
    from catalog.services.research import book_knowledge as bk, scan_dependencies as sd
    from catalog.services.academic_reading import digest
    task = graph.task
    live = set(baseline["units"])
    before = sd.render(graph, live, guard)
    check(bound.current(task) == existing and not task.readings.pending, "changed_native_subset")
    candidates = []
    for mid, (direct, context) in usage.items():
        linked = direct | context
        if (direct and context and len(linked) < len(bound.sheet.blocks)
                and not linked & bound.warnings.keys()
                and bound.sheet.graph.affected([mid]) == linked):
            candidates.append((-len(linked), -len(direct), mid))
    check(candidates, "no_mixed_dependency")
    _, _, mid = min(candidates)
    direct, context = usage[mid]
    stamp, withdrawn = state
    state[:] = [key(["drill", stamp, mid]), withdrawn | {mid}]
    task.sync()
    affected = task.held & live
    check(affected & bound.sheet.blocks.keys() == direct | context
          and not affected & task.readings.pages.keys(), "wrong_effect")
    held = cycle.knowledge.check_links(graph, verified, guard)
    delta = bk.delta(baseline, held)
    change = delta["units"]
    check(set(change["removed"]) == affected and not change["added"] and not change["changed"]
          and set(delta["pages"]["changed"]) == {task.targets[u] for u in affected}, "wrong_delta")
    altered = sd.render(graph, live - affected, guard)
    page = bound.current(task)
    draft = page["draft"]
    text = draft["content"] + "\n\n> " + DRILL
    draft.update(content=text, revision=digest([text,draft["dependencies"]]))
    check(altered["routes"] < before["routes"] and altered["positions"] <= before["positions"]
          and all(not any(p.unit == uid for _,_,p in graph.lookup(excerpt=pid))
                  for uid in affected for pid,_ in graph.links[uid].evidence), "unhidden")
    state[:] = [key(["release", stamp, mid]), withdrawn]
    task.sync()
    check(affected <= task.readings.pending and not affected & task.readings.pages.keys(), "early_release")
    check(cycle.knowledge.check_links(graph, verified, guard) == baseline
          and sd.render(graph, live, guard) == before and bound.current(task) == existing, "bad_restore")
    stats = dict(active=len(live), direct=len(direct), context=len(context), total=len(affected),
                 sheets=len(delta["pages"]["changed"]), removed_routes=before["routes"]-altered["routes"],
                 removed_positions=before["positions"]-altered["positions"])
    return page, dict(sentence=mid, before=key(before), held=key(altered), change=delta, counts=stats)


def assemble(guard, store, args):
    from catalog.services.research import (book_knowledge as bk, reading_attribution as ra,
                                          scan_dependencies as sd, worksheet_sources as sources)
    from catalog.services.retrieval import ordered_wiki
    import ordered_desk as ui
    parent, pages, prior, kb, recheck = cycle.assemble(guard,store,args)
    fetch = cycle.compile_book.fetcher(store)
    base = fetch(parent)
    layout = fetch(base["layout"])
    head, receipt = ui.compilation(ui.latest())
    current = desk.last(BASE/bk.STATUS)
    check(current["checkpoint"] == base["knowledge"] and args.after == head["checkpoint"]
          and cycle.reconcile(kb,pages,prior) == 4, "changed_heads")
    which = fetch(cycle.vue.AUDIT)["series"][0]["index"]
    selected = set(dict(pages[1]["draft"]["dependencies"]))
    bindings = []

    def bind(n, book, records, units):
        if n != which:
            return
        check(book.source["access"] == "public" and selected <= units, "unavailable")
        part = fetch(receipt["books"][book.source["edition"]])
        findings = ra.assess(book,part,records,fetch,guard)
        subset = [r for r in records if any(e["unit"]["id"] in selected for e in r["entries"])]
        queue = fetch(part["queue"])
        sheet, = ordered_wiki.pages(book,subset,queue,"",guard)
        bindings.append((sheet,findings,sources.witnesses(records,selected)))

    result = cycle.knowledge.run(guard,store,False,inspect_book=bind,expected=(head,current))
    stamp, live, graph, _, verified, state, *_ = result
    check(stamp == base["knowledge"] and live == fetch(stamp)["result"], "wrong_knowledge")
    sheet, findings, usage = bindings[0]
    sheet.heading = graph.task.pages[sheet.spec["page_metadata"]["projection"]].heading
    disputed = layout["disputed"]
    bound = sources.BoundWorksheet(sheet,pages[1],pages[3],findings,disputed["units"])
    state[:] = [key(["layout",args.after]), state[1] | set(layout["contexts"])]
    check(cycle.knowledge.check_links(graph,verified,guard) == disputed and
          sd.render(graph,set(disputed["units"]),guard) == layout["preview"], "changed_layout")
    hold, impact = transitions(graph,state,verified,disputed,bound,usage,pages[3],guard)
    pages.extend([hold,pages[3]])
    house = prior.home/"source-drill"
    house.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(house)
    journal = Continuation(prior, Journal(house))
    confirmed = prefix(kb,pages,journal)
    hashes = {prior.path(i,k).name:sha(prior.path(i,k)) for i in range(1,5) for k in ("intent","verified")}
    def programs():
        return [sha(Path(m)) for m in (__file__, sources.__file__, cycle.__file__, cycle.vue.__file__)]
    proof = dict(parent=parent, code=programs(), source=args.after, exercise=True, publication=False,
                 baseline=hashes, stages=list(map(key,pages)), impact=impact, target=key(kb))
    seal = key(proof)
    store.put(seal,proof)
    check(fetch(seal)==proof,"proof")
    def current_source():
        recheck()
        check(programs() == proof["code"] and all(sha(prior.home/p)==h for p,h in hashes.items())
              and adopted.target()==kb, "changed")
    current_source()
    print("source drill",seal,"confirmed",confirmed,"impact",impact["counts"],flush=True)
    return seal,pages,journal,kb,current_source


class Client(adopted.Native):
    """Only version-conditional updates at the two exact preflighted transitions."""
    def __init__(self, client, pages, recheck):
        super().__init__(client, pages[0]["spec"]["slug"])
        self.pages, self.recheck = pages, recheck

    def read(self):
        row = super().read()
        check(row and type(row["version"]) is int and 4 <= row["version"] <= 6, "wrong_head")
        return row

    def apply(self, spec, content, n):
        from d2_wiki_revision import MARK
        check(type(n) is int and n in (4, 5) and spec == self.pages[n]["spec"]
              and spec["slug"] == self.slug and spec["status"] == "draft"
              and content == self.pages[n]["draft"]["content"], "outside_plan")
        self.private()
        self.recheck()
        self.calls += 1
        result = self.c.session.put(self.page,headers=MARK,json=dict(version=n,status="draft",content=content))
        check(result.status_code == 200, "revision_conflict")
        return result.json()


def deliver(client, config, where, sample, pages, journal, kb, recheck):
    from edition_audit import expected_documents, inventory
    original = expected_documents(client,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    def baseline():
        return adopted.meter(client),inventory(client,original,config["embedding"],client.guard)
    before = baseline()
    native = Client(client,pages,recheck)
    def verify():
        recheck()
        check(native.kb == kb and sample("revision"), "different_instance")
        native.private()
    verify()
    n = native.read()["version"]
    confirmed = prefix(kb,pages,journal)
    check(confirmed <= n <= confirmed+1, "wrong_remote_prefix")
    states = write_series(pages,journal,native,verify)
    calls = native.calls
    again = write_series(pages,journal,native,verify)
    check(native.calls == calls == 6-n and again == ["complete","complete"]
          and prefix(kb,pages,journal) == 6 and baseline() == before, "not_restored")
    log(where,"verified",versions=6,writes=calls,first=n,states=states,repeat_writes=0,publication=False)


def driver():
    js = cycle.driver()
    for old, new in (
        ("page.version===4","page.version===6"),
        ("hash(page.content)===job.versions[3]","hash(page.content)===job.versions[5]"),
        ("filter({hasText:'v4'})","filter({hasText:'v6'})"),
        ("for(const version of [3,2,1])","for(const version of [5,4,3,2,1])"),
        ("visible.includes(job.warning)","visible.includes(job.warning) && !visible.includes(job.drill)"),
        ("checks.push(text.startsWith(prefix)", "checks.push((text.includes(job.drill)===(version===5))&&text.startsWith(prefix)"),
    ):
        check(js.count(old) == 1, "changed_driver")
        js = js.replace(old,new)
    return js


def browser_job(pages):
    from catalog.services.academic_reading import digest
    job = cycle.browser_job(pages[:4])
    for page in pages[4:]:
        text = page["draft"]["content"]
        job["lengths"].append(len((job["title"]+"\n\n"+text).encode("utf-16-le"))//2)
        job["versions"].append(digest(text))
    job["drill"] = DRILL
    check(len(set(job["lengths"][:5])) == 5 and pages[5] == pages[3]
          and len(pages) == 6 and pages[4]["draft"]["content"].count(DRILL) == 1, "wrong_history")
    return job


def inspect_vue(where, config, guard, job):
    engine = cycle.vue.history.vue
    with patch.object(engine,"driver",driver):
        browser = engine.Vue(where,config["kb"],guard)
    try:
        check(browser.send("start")["ok"] and browser.send("login")["ok"], "browser_login")
        result = browser.send("wikiDraft",**job)
        state = browser.send("state")["value"]
        v = result["value"]
        check(result["ok"] and v["draft"] and v["notice"] and v["links"] == len(job["links"])
              and v["readerMatch"] and v["checks"] == [True]*5 and v["active"] == 1
              and v["rows"] == v["automatic"] == 6 and v["manual"] == 0, "history_mismatch")
        check(state["login"] == 1 and state["authStatus"] == 200 and
              all(state["seen"].get(k) for k in ("wiki","history")) and not any(
                  state[k] for k in ("external","blocked","refresh","errors","uiErrors")), "browser_activity")
        log(where,"verified",versions=6,urls=len(job["links"]),notice=v["notice"],draft_badges=v["badge"])
    finally:
        browser.close()


def run(guard,store,args):
    seal,pages,journal,kb,recheck = assemble(guard,store,args)
    job = browser_job(pages)
    driver()
    print("projection",seal,"links",len(job["links"]),"sizes",[len(p["draft"]["dependencies"]) for p in pages],
          "bytes",[len(p["draft"]["content"].encode()) for p in pages],flush=True)
    if not (args.deliver or args.vue):
        return
    check((args.deliver or args.vue)==seal, "different_plan")
    if args.vue:
        check(prefix(kb,pages,journal)==6, "not_confirmed")
    desk.verify_directory(FOLDER)
    mode = "delivery" if args.deliver else "vue"
    where = FOLDER/("source-"+mode+"-"+str(time.time_ns()))
    where.mkdir(mode=0o700)
    log(where,"selected",seal=seal,directory=where.name)
    print("directory",where.name,flush=True)
    def normal():
        guard()
        if mac_level()!=1:
            log(where,"deferred",reason="memory_warning")
            raise InterruptedError("memory_warning")
    normal()
    size = (ROOT/"usage.jsonl").stat().st_size
    program,pin = (WIKI_BUILD,WIKI_SHA) if args.deliver else (None,None)
    with active(where,normal,program,pin) as sample:
        normal()
        adopted.confinement()
        recheck()
        config = read(ROOT/"kb.json")
        original = read(ROOT/"phase3-20261224/receipt.json")
        check(original["kb"]==config["kb"],"different_scope")
        if args.deliver:
            client = Pilot(config,original["bindings"],normal)
            try:
                client.login(ROOT/"admin.json",config)
                log(where,"login",normal=True)
                deliver(client,config,where,sample,pages,journal,kb,recheck)
            finally:
                client.close()
        else:
            inspect_vue(where,config,normal,job)
        recheck()
        check(sample("final") and (ROOT/"usage.jsonl").stat().st_size==size, "activity")
    log(where,"complete",seal=seal,models=0,versions=6,production=False)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--deliver")
    mode.add_argument("--vue")
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    safe(lambda:protected("source-worksheet",False,lambda guard,store:run(guard,store,args)))

"""Two overlapping holds on one existing isolated machine draft. No create, delete or publish."""
from argparse import ArgumentParser
from itertools import combinations
from pathlib import Path
import time
from unittest.mock import patch

from books import worksheet_sources as prior
from books.verify_worksheet_cycle import same_exercise
from corrections.restart import Journal
from d2_bound_service import FOLDER, ROOT, Pilot, active, check, desk, log, mac_level, read, sha
from d2_discourse_plan import key
from scholar.edition_trial import StrictProbe, session

ORIGINAL = "67392862068c02d37277b918895287fe6a23ab061f73308119c687aacf8c50e7"
NOTES = ("隔离演练，原书未作改动。暂缓甲处所涉稿件。",
         "隔离演练，原书未作改动。甲、乙两处同时暂缓。",
         "隔离演练，原书未作改动。已复核甲处，乙处及共同涉及的稿件仍暂缓。")


class Continuation:
    """Never write into the six original acknowledgements, including on reconnect."""
    def __init__(self, previous, following):
        self.previous, self.following = previous, following

    def read(self, n, kind):
        check(type(n) is int and 1 <= n <= 11, "unplanned_read")
        return (self.previous if n <= 6 else self.following).read(n, kind)

    def put(self, n, kind, value):
        check(type(n) is int and 7 <= n <= 10, "unplanned_write")
        self.following.put(n, kind, value)


def prefix(kb, pages, journal):
    from catalog.services.academic_reading import digest
    check(len(pages) == 10 and pages[5] == pages[9] and prior.prefix(kb,pages[:6],journal.previous)==6,
          "wrong_history")
    last = journal.read(6, "verified")
    page, head = last["page"], last["projection"]
    base = pages[5]["draft"]["dependencies"]
    original = set(dict(base))
    sets = []
    confirmed = 6
    for i, entry in enumerate(pages[6:],7):
        draft = entry["draft"]
        body, deps = draft["content"], draft["dependencies"]
        kept = set(dict(deps))
        check(kept and deps == [row for row in base if row[0] in kept] and entry["spec"] == pages[5]["spec"]
              and draft["status"] == "draft" and draft["publication_eligible"] is draft["retrieval_eligible"] is False
              and draft["revision"] == digest([body,deps]) and
              all(body.count(text)==int(i==j) for j,text in enumerate(NOTES,7)), "invalid_projection")
        sets.append(original-kept)
        proof = digest(deps)
        head = digest([head,i,digest(body),proof])
        expected = dict(version=i,projection=head,proof=proof,page=page)
        intent, ack = journal.read(i,"intent"), journal.read(i,"verified")
        check(intent is None or (confirmed==i-1 and intent==expected), "wrong_intent")
        if ack is not None:
            check(ack == intent, "unconfirmed")
            confirmed = i
    a, both, b, none = sets
    check(a & b and a-b and b-a and a|b == both and not none and
          all(journal.read(11,k) is None for k in ("intent","verified")), "invalid_progression")
    return confirmed


def choose(uses, warnings):
    pairs = []
    for a,b in combinations(sorted(uses),2):
        left, right = set.union(*uses[a]), set.union(*uses[b])
        if ((left|right) & warnings or not (left-right and right-left and left&right)
                or not uses[a][0] or not uses[b][0]):
            continue
        pairs.append((-len(left&right),-len(left|right),a,b))
    check(pairs,"no_overlapping_sources")
    return min(pairs)[-2:]


def series(view, existing, current):
    from catalog.services.academic_reading import digest
    a,b = choose(view.uses,view.warnings.keys())
    check(view.project({},current)[0]==existing,"different_basis")
    stages, counts = [], []
    for i, active in enumerate(({"A":a},{"A":a,"B":b},{"B":b},{})):
        page, stat = view.project(active,current)
        draft = page["draft"]
        if active:
            text = draft["content"] + "\n\n> " + NOTES[i]
            draft.update(content=text,revision=digest([text,draft["dependencies"]]))
        counts.append(stat)
        stages.append(page)
    check(stages[-1]==existing,"failed_restore")
    return stages,counts


def assemble(guard, store, args):
    from catalog.services.research import worksheet_holds as holds, reading_attribution as ra
    from catalog.services.retrieval import ordered_wiki
    cycle = prior.cycle
    parent, pages, old, kb, recheck = prior.assemble(guard,store,args)
    fetch = cycle.compile_book.fetcher(store)
    same_exercise(fetch(ORIGINAL),fetch(parent),fetch)
    check(prior.prefix(kb,pages,old)==6,"unconfirmed_baseline")
    plan, items, access, receipt, current = cycle.shelf_step.prepare(guard,store,args)
    item = items[fetch(cycle.vue.AUDIT)["series"][0]["index"]-1]
    check(item["access"]=="public","not_public")
    part = fetch(receipt["books"][item["edition"]])
    book,records,queue,title = cycle.knowledge.reopen(item,access,part,guard)
    ids = set(dict(pages[1]["draft"]["dependencies"]))
    findings = ra.assess(book,part,records,fetch,guard)
    subset = [r for r in records if any(e["unit"]["id"] in ids for e in r["entries"])]
    sheet, = ordered_wiki.pages(book,subset,queue,title,guard)
    view = holds.WorksheetHolds(sheet,pages[1],pages[5],findings,
                                fetch(plan["layout"])["disputed"]["units"],records)
    extension, stats = series(view,pages[5],current)
    pages.extend(extension)
    home = old.following.home/"overlap"
    home.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(home)
    journal = Continuation(old,Journal(home))
    confirmed = prefix(kb,pages,journal)
    def identity():
        return dict(parent=parent, original=ORIGINAL, target=key(kb), view=view.identity,
                    previous=[sha(old.path(i,k)) for i in range(1,7) for k in ("intent","verified")],
                    stages=list(map(key,pages)), counts=stats, exercise=True, publication=False,
                    code=[sha(Path(p)) for p in (__file__,holds.__file__,prior.__file__,cycle.__file__,
                                                 cycle.knowledge.__file__,ordered_wiki.__file__)])
    proof = identity()
    seal = key(proof)
    store.put(seal,proof)
    check(fetch(seal)==proof,"changed_plan")
    def live():
        current()
        recheck()
        check(identity()==proof and prior.prefix(kb,pages[:6],old)==6,"changed_inputs")
    live()
    print("overlap",seal,"confirmed",confirmed,"sizes",[len(p["draft"]["dependencies"]) for p in pages],
          "direct+context",[(r["cited"],r["context_only"]) for r in stats],flush=True)
    return seal,pages,journal,kb,live


class Client(prior.adopted.Native):
    def __init__(self, client, pages, recheck):
        super().__init__(client,pages[5]["spec"]["slug"])
        self.pages,self.recheck = pages,recheck

    def read(self):
        row = super().read()
        check(row and type(row["version"]) is int and 6 <= row["version"] <= 10,"foreign_head")
        return row

    def apply(self,spec,content,n):
        from d2_wiki_revision import MARK
        check(type(n) is int and 6<=n<10 and spec==self.pages[n]["spec"] and spec["slug"]==self.slug
              and spec["status"]=="draft" and content==self.pages[n]["draft"]["content"], "outside_plan")
        self.private()
        self.recheck()
        self.calls += 1
        response = self.c.session.put(self.page, headers=MARK, json=dict(version=n,status="draft",content=content))
        check(response.status_code==200, "revision_conflict")
        return response.json()


def deliver(client, config, where, sample, pages, journal, kb, live):
    from edition_audit import expected_documents, inventory
    original = expected_documents(client,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    def baseline():
        return prior.adopted.meter(client),inventory(client,original,config["embedding"],client.guard)
    before = baseline()
    native = Client(client,pages,live)
    def verify():
        live()
        check(native.kb==kb and sample("revision"),"wrong_service")
        native.private()
    verify()
    n = native.read()["version"]
    confirmed = prefix(kb,pages,journal)
    check(confirmed<=n<=confirmed+1,"unknown_remote_state")
    states = prior.write_series(pages,journal,native,verify)
    calls = native.calls
    again = prior.write_series(pages,journal,native,verify)
    check(native.calls==calls==10-n and again==["complete","complete"] and prefix(kb,pages,journal)==10
          and baseline()==before,"restore_failed")
    log(where,"verified",versions=10,writes=calls,first=n,states=states,repeat_writes=0,publication=False)


def driver():
    script = prior.driver()
    for old,new in (
        ("page.version===6","page.version===10"),
        ("hash(page.content)===job.versions[5]","hash(page.content)===job.versions[9]"),
        ("filter({hasText:'v6'})","filter({hasText:'v10'})"),
        ("filter({hasText:'v1'})","filter({hasText:/v1(?![0-9])/})"),
        ("filter({hasText:'v'+version})","filter({hasText:new RegExp('v'+version+'(?![0-9])')})"),
        ("for(const version of [5,4,3,2,1])","for(const version of [9,8,7,6,5,4,3,2,1])"),
        ("checks.push((text.includes(job.drill)", "checks.push(job.notes.every((t,i)=>text.includes(t)===(version===i+7))&&(text.includes(job.drill)"),
    ):
        check(script.count(old)==1,"changed_ui")
        script = script.replace(old,new)
    return script


def browser_job(pages):
    from catalog.services.academic_reading import digest
    job = prior.browser_job(pages[:6])
    for p in pages[6:]:
        text = p["draft"]["content"]
        job["lengths"].append(len((job["title"]+"\n\n"+text).encode("utf-16-le"))//2)
        job["versions"].append(digest(text))
    job["notes"] = NOTES
    check(len(pages)==10 and pages[5]==pages[9] and len(set(job["lengths"]))==8,"wrong_history")
    return job


def inspect_vue(where,config,guard,job):
    engine = prior.cycle.vue.history.vue
    with patch.object(engine,"driver",driver):
        browser = engine.Vue(where,config["kb"],guard)
    try:
        check(browser.send("start")["ok"] and browser.send("login")["ok"],"browser_login")
        result = browser.send("wikiDraft",**job)
        state = browser.send("state")["value"]
        v = result.get("value",{})
        check(result["ok"] and v["draft"] and v["notice"] and v["links"]==len(job["links"]) and
              v["readerMatch"] and v["checks"]==[True]*9 and v["active"]==1 and
              v["rows"]==v["automatic"]==10 and v["manual"]==0,"wrong_versions")
        check(state["login"]==1 and state["authStatus"]==200 and all(state["seen"].get(k) for k in
              ("wiki","history")) and not any(state[k] for k in ("external","blocked","refresh","errors","uiErrors")),
              "unexpected_activity")
        log(where,"verified",versions=10,urls=v["links"],notice=v["notice"],draft_badges=v["badge"])
    finally:
        browser.close()


def run(guard,store,args):
    from books.shelf_session import scheduled_pause
    seal,pages,journal,kb,live = assemble(guard,store,args)
    job = browser_job(pages)
    driver()
    if not (args.deliver or args.vue):
        return
    check((args.deliver or args.vue)==seal,"wrong_plan")
    if args.vue:
        check(prefix(kb,pages,journal)==10,"unconfirmed")
    desk.verify_directory(FOLDER)
    where = FOLDER/(("overlap-delivery-" if args.deliver else "overlap-vue-")+str(time.time_ns()))
    where.mkdir(mode=0o700)
    log(where,"selected",seal=seal,directory=where.name)
    print("directory",where.name,flush=True)
    def safe():
        guard()
        if mac_level()!=1:
            raise InterruptedError("pressure")
    reason = scheduled_pause()
    if reason:
        log(where,"deferred",reason=reason)
        raise InterruptedError(reason)
    safe()
    size = (ROOT/"usage.jsonl").stat().st_size
    program,pin = (prior.WIKI_BUILD,prior.WIKI_SHA) if args.deliver else (None,None)
    with active(where,safe,program,pin) as sample:
        safe()
        prior.adopted.confinement()
        live()
        config = read(ROOT/"kb.json")
        original = read(ROOT/"phase3-20261224/receipt.json")
        check(original["kb"]==config["kb"],"different_scope")
        if args.deliver:
            client = Pilot(config,original["bindings"],safe)
            try:
                client.login(ROOT/"admin.json",config)
                log(where,"login",normal=True)
                deliver(client,config,where,sample,pages,journal,kb,live)
            finally:
                client.close()
        else:
            inspect_vue(where,config,safe,job)
        live()
        check(sample("final") and (ROOT/"usage.jsonl").stat().st_size==size,"activity")
    log(where,"complete",seal=seal,models=0,versions=10,production=False)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--deliver")
    mode.add_argument("--vue")
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("worksheet-overlap",False,lambda check,store:run(check,store,args)))

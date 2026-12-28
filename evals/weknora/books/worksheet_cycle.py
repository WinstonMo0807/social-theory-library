"""One existing isolation worksheet only. Default to read-only reconciliation, without login."""
from argparse import ArgumentParser
from pathlib import Path
import re
import time
from unittest.mock import patch

from books import worksheet_vue as vue, shelf_step, knowledge, compile_book
from contexts.session import protected, safe
from corrections.restart import Journal
from d2_bound_service import BASE, ROOT, FOLDER, Pilot, active, check, desk, freeze, log, mac_level, read, sha
from d2_discourse_plan import key
from d2_ordered_native import adopted, current, folder, selection, write_series, resident, WIKI_BUILD, WIKI_SHA


def reconcile(kb, pages, journal):
    """Validate even an interrupted send against the expected immutable prefix."""
    from catalog.services.academic_reading import digest
    spec = pages[0]["spec"]
    head = digest(["continuous-wiki-1",kb,spec])
    page = None
    confirmed = 0
    for i, row in enumerate(pages,1):
        draft = row["draft"]
        body, deps = draft["content"], draft["dependencies"]
        check(row["spec"] == spec and draft["status"] == spec["status"] == "draft"
              and draft["publication_eligible"] is False and draft["retrieval_eligible"] is False
              and body and draft["revision"] == digest([body,deps]), "changed_draft")
        proof = digest(deps)
        head = digest([head,i,digest(body),proof])
        stamp = dict(version=i,projection=head,proof=proof)
        intent, ack = journal.read(i,"intent"), journal.read(i,"verified")
        if intent is not None:
            check(confirmed == i-1 and intent == dict(stamp,page=page), "wrong_intent")
        if ack is not None:
            page = page or ack["page"]
            check(page and intent and ack == dict(stamp,page=page), "wrong_acknowledgement")
            confirmed = i
    check(2 <= confirmed <= 4 and len(pages) == 4
          and not any(journal.read(5,k) is not None for k in ("intent","verified")), "unexpected_prefix")
    return confirmed


def assemble(guard,store,args):
    from catalog.services.research import reading_attribution as ra, reading_alternatives as alt
    from catalog.services.research import scan_dependencies as sd, scan_queue, worksheet_review as review
    from catalog.services.retrieval import ordered_wiki
    from resource_cycle import inactive
    check(inactive() and not resident(guard) and sha(WIKI_BUILD)==WIKI_SHA, "not_idle")
    adopted.confinement()
    fetch = compile_book.fetcher(store)
    audit = fetch(vue.AUDIT)
    pages, fresh = current(guard,audit)
    gate = selection(audit)
    home = folder(audit)
    selection_file = home/("selection-"+key(gate)+".json")
    check(not selection_file.is_symlink() and sha(selection_file)==vue.SELECTION
          and read(selection_file)==gate, "wrong_recipient")
    plan,items,access,receipt,latest = shelf_step.prepare(guard,store,args)
    policy = fetch(plan["layout"])
    visible = alt.usable(fetch(plan["knowledge"]),desk.last(BASE/sd.STATUS),policy,sd.VERSION,scan_queue.INDEX)
    item = items[audit["series"][0]["index"]-1]
    check(item["access"]=="public", "not_public")
    part = fetch(receipt["books"][item["edition"]])
    book,records,queue,title = knowledge.reopen(item,access,part,guard)
    findings = ra.assess(book,part,records,fetch,guard)
    ids = {uid for uid,_ in pages[1]["draft"]["dependencies"]}
    subset = [r for r in records if any(e["unit"]["id"] in ids for e in r["entries"])]
    sheet, = ordered_wiki.pages(book,subset,queue,title,guard)
    pages.extend(review.revisions(sheet,pages[1],findings,visible))
    sizes = [len(p["draft"]["dependencies"]) for p in pages]
    check(sizes == [15,51,50,51] and pages[-1]["draft"]["content"].count(review.NOTICE)==1,
          "outside_exercise")
    journal = Journal(home)
    kb = adopted.target()
    prefix = reconcile(kb,pages,journal)
    base = {p.name:sha(p) for i in (1,2) for k in ("intent","verified") for p in [journal.path(i,k)]}
    proof = dict(selection=vue.SELECTION,source=args.after,knowledge=plan["knowledge"],layout=plan["layout"],
                 baseline=base,stages=[key(p) for p in pages],sizes=sizes,publication=False,
                 code=[sha(Path(m)) for m in (__file__,review.__file__,ra.__file__,vue.__file__)])
    seal = key(proof)
    store.put(seal,proof)
    check(fetch(seal)==proof,"unsealed")
    print("worksheet",seal,sizes,"confirmed",prefix,flush=True)

    def recheck():
        guard()
        latest()
        fresh()
        check(selection(audit)==gate and sha(selection_file)==vue.SELECTION and adopted.target()==kb
              and all(sha(home/name)==stamp for name,stamp in base.items()),"changed")
    recheck()
    return seal,pages,journal,kb,recheck


class ReviewClient(adopted.Native):
    """No create or arbitrary edit. Version-conditional updates only on the two audited transitions."""
    def __init__(self,client,pages,recheck):
        super().__init__(client,pages[0]["spec"]["slug"])
        self.pages,self.recheck = pages,recheck

    def read(self):
        row = super().read()
        check(row and type(row["version"]) is int and 2<=row["version"]<=4,"wrong_live_page")
        return row

    def apply(self,spec,content,n):
        from d2_wiki_revision import MARK
        check(type(n) is int and n in (2,3) and spec==self.pages[n]["spec"]
              and spec["slug"]==self.slug and spec["status"]=="draft"
              and content==self.pages[n]["draft"]["content"], "outside_plan")
        self.private()
        self.recheck()
        self.calls += 1
        result = self.c.session.put(self.page,headers=MARK,
            json=dict(version=n,status="draft",content=content))
        check(result.status_code==200,"revision_conflict")
        return result.json()


def deliver(client,config,where,sample,pages,journal,kb,recheck):
    from edition_audit import expected_documents, inventory
    old = expected_documents(client,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    def baseline():
        return adopted.meter(client),inventory(client,old,config["embedding"],client.guard)
    before = baseline()
    native = ReviewClient(client,pages,recheck)
    def verify():
        recheck()
        check(native.kb==kb and sample("revision"), "wrong_instance")
        native.private()
    verify()
    states = write_series(pages,journal,native,verify)
    calls = native.calls
    again = write_series(pages,journal,native,verify)
    check(calls==native.calls<=2 and again==["complete","complete"] and baseline()==before
          and reconcile(kb,pages,journal)==4, "changed_inventory")
    log(where,"verified",versions=4,writes=calls,states=states,repeat_writes=0,publication=False)


def driver():
    script = vue.driver()
    for old,new in [
        ("page.version===2","page.version===4"),
        ("hash(page.content)===job.versions[1]","hash(page.content)===job.versions[3]"),
        ("filter({hasText:'v2'})","filter({hasText:'v4'})"),
        ("for(const version of [1])","for(const version of [3,2,1])"),
        ("job.firstLength","job.lengths[version-1]"),
        ("const notice=(await body.innerText()).includes('未经学术审核')",
         "const visible=await body.innerText();const notice=visible.includes('未经学术审核') && visible.includes(job.warning)"),
    ]:
        check(script.count(old)==1,"changed_selector")
        script = script.replace(old,new)
    return script


def browser_job(pages):
    from catalog.services.academic_reading import digest
    from catalog.services.research.worksheet_review import NOTICE
    spec = pages[0]["spec"]
    bodies = [p["draft"]["content"] for p in pages]
    def links(body):
        urls = re.findall(r"\]\((https://books\.winstonmo\.com/reader/[^)]+)\)",body)
        check(urls and len(urls)==body.count("]("),"non_reader_link")
        return [digest(url) for url in urls]
    lengths = [len((spec["title"]+"\n\n"+v).encode("utf-16-le"))//2 for v in bodies]
    check(len(set(lengths))==4 and links(bodies[1])==links(bodies[3])
          and len(links(bodies[2]))<len(links(bodies[3])), "wrong_restore")
    return dict(slug=spec["slug"],title=spec["title"],versions=list(map(digest,bodies)),
                lengths=lengths,links=links(bodies[-1]),warning=NOTICE)


def inspect_vue(where,config,guard,job):
    engine = vue.history.vue
    with patch.object(engine,"driver",driver):
        browser = engine.Vue(where,config["kb"],guard)
    try:
        check(browser.send("start")["ok"] and browser.send("login")["ok"],"browser_login")
        result = browser.send("wikiDraft",**job)
        state = browser.send("state")["value"]
        v = result.get("value",{})
        check(result["ok"] and v["draft"] and v["notice"] and v["links"]==len(job["links"])
              and v["readerMatch"] and v["checks"]==[True]*3 and v["active"]==1
              and v["rows"]==v["automatic"]==4 and v["manual"]==0, "history_mismatch")
        check(state["login"]==1 and state["authStatus"]==200 and
              all(state["seen"].get(k) for k in ("wiki","history")) and not any(
                  state[k] for k in ("external","blocked","refresh","errors","uiErrors")), "browser_activity")
        log(where,"verified",versions=4,urls=len(job["links"]),notice=v["notice"],draft_badges=v["badge"])
    finally:
        browser.close()


def run(guard,store,args):
    seal,pages,journal,kb,recheck = assemble(guard,store,args)
    job = browser_job(pages)
    driver()
    print("reader links",len(job["links"]),"bytes",[len(p["draft"]["content"].encode()) for p in pages],flush=True)
    if not args.deliver and not args.vue:
        return
    check((args.deliver or args.vue)==seal, "not_selected")
    if args.vue:
        check(reconcile(kb,pages,journal)==4, "not_confirmed")
    desk.verify_directory(FOLDER)
    mode = "delivery" if args.deliver else "vue"
    where = FOLDER/("voice-"+mode+"-"+str(time.time_ns()))
    where.mkdir(mode=0o700)
    log(where,"selected",seal=seal,directory=where.name)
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
    log(where,"complete",seal=seal,models=0,versions=4,production=False)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--deliver")
    mode.add_argument("--vue")
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    safe(lambda:protected("voice-worksheet",False,lambda guard,store:run(guard,store,args)))

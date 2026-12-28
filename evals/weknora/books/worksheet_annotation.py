"""Attach an evidence review to exactly one existing isolated machine page. Prepare by default."""
from argparse import ArgumentParser
from pathlib import Path
import re
import time
from unittest.mock import patch

from books import worksheet_overlap as old, worksheet_evidence as annotation
from corrections.restart import Journal
from d2_bound_service import FOLDER, ROOT, Pilot, active, check, desk, log, mac_level, read, sha
from d2_discourse_plan import key
from scholar.edition_trial import StrictProbe, session

BASELINE = "6a13e0935e6cefa8463f6e32e1d9d06cad022f2094c927f3860e5e75b7a55315"
PROOF = "9af4d3e535a9c924ddfd6e0365ce678ecbfc773a7c377cfe626871855889e190"
INVENTORY = "c50d6f75db03239aa4602a7081a0e821612410dcd89ce3f472f8cbc9d7b058bc"
cycle=old.prior.cycle


class Next:
    def __init__(self, prior, following):
        self.prior=prior
        self.following=following

    def read(self,i,kind):
        check(type(i) is int and 1<=i<=12,"outside_history")
        return (self.prior if i<=10 else self.following).read(i,kind)

    def put(self,i,kind,value):
        check(type(i) is int and i==11,"protected_history")
        self.following.put(i,kind,value)


def verified(kb,pages,journal):
    from catalog.services.academic_reading import digest
    check(len(pages)==11 and old.prefix(kb,pages[:10],journal.prior)==10,"not_at_ten")
    page=pages[-1]
    draft=page["draft"]
    deps=draft["dependencies"]
    body=draft["content"]
    check(page["spec"]==pages[9]["spec"] and draft["status"]=="draft" and
          draft["publication_eligible"] is draft["retrieval_eligible"] is False
          and [k for k,_ in deps]==[k for k,_ in pages[9]["draft"]["dependencies"]]
          and draft["revision"]==digest([body,deps]) and body!=pages[9]["draft"]["content"],"changed_scope")
    last=journal.read(10,"verified")
    expected=dict(page=last["page"],version=11,proof=digest(deps),
                  projection=digest([last["projection"],11,digest(body),digest(deps)]))
    intent,ack=journal.read(11,"intent"),journal.read(11,"verified")
    check((intent is None or intent==expected) and (ack is None or ack==intent)
          and all(journal.read(12,k) is None for k in ("intent","verified")),"altered_prefix")
    return 10 if ack is None else 11


def assemble(guard,store,args):
    from catalog.services.research import worksheet_evidence as ev,compilation_receipts
    from catalog.services.research import reading_alternatives as alt,scan_dependencies as sd,scan_queue
    previous,pages,journal,kb,live=old.assemble(guard,store,args)
    fetch=cycle.compile_book.fetcher(store)
    proof=fetch(PROOF)
    inv=fetch(INVENTORY)
    check(previous==proof["seal"]==BASELINE and old.prefix(kb,pages,journal)==10,"wrong_history")
    plan,items,access,receipt,current=cycle.shelf_step.prepare(guard,store,args)
    policy=fetch(plan["layout"])
    allowed=alt.usable(fetch(plan["knowledge"]),desk.last(cycle.BASE/sd.STATUS),policy,sd.VERSION,scan_queue.INDEX)
    selected,=fetch(cycle.vue.AUDIT)["series"]
    item=items[selected["index"]-1]
    group=selected["projection"]
    check(item["access"]=="public" and group in inv["projections"] and not inv["publication"]
          and all(plan[k]==inv[k] for k in ("source","knowledge","layout")),"wrong_edition")
    part=fetch(receipt["books"][item["edition"]])
    book,records,queue,title=cycle.knowledge.reopen(item,access,part,guard)
    proposals=ev.attribution.assess(book,part,records,fetch,guard)
    admitted=set(dict(pages[-1]["draft"]["dependencies"]))
    check(admitted<=allowed,"held_source")
    subset=[r for r in records if any(e["unit"]["id"] in admitted for e in r["entries"])]
    sheet,=ev.wiki.pages(book,subset,queue,title,guard)
    check(sheet.render()==pages[1],"original_scope")
    answers=compilation_receipts.bound(fetch,fetch(part["entry"]["ledger"]),part["entry"])
    annotated,counts=annotation.inspect(book,subset,sheet,proposals,admitted,answers,guard)
    # Keep the original verifier's ten-version list intact for every live check.
    pages=[*pages,annotated.page]
    text=pages[-1]["draft"]["content"]
    check(counts["drafts"]==len(admitted) and counts["blocked"]==0 and counts["groups"]>0
          and counts["scope_ranges"]>0 and counts["voice"]==text.count(ev.worksheet_review.NOTICE)==1
          and text.count(ev.NOTICE)==1 and not any(n in text for n in old.NOTES),"lost_warnings")
    home=journal.following.home/"annotations"
    home.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(home)
    extension=Next(journal,Journal(home))
    def sources():
        return [sha(Path(f)) for f in (annotation.__file__,ev.__file__,ev.scope.__file__,
                ev.attribution.__file__,annotation.prior.__file__,ev.wiki.__file__)]
    def receipts():
        return {p.name:sha(p) for i in range(1,11) for k in ("intent","verified")
                for p in [(journal.previous if i<=6 else journal.following).path(i,k)]}
    def freeze():
        check(receipts()==proof["journal"] and sources()==inv["code"],"drift")
        return dict(inventory=INVENTORY,history=PROOF,baseline=previous,selection=cycle.vue.SELECTION,
                    code=sha(Path(__file__)),target=key(kb),stages=list(map(key,pages)),
                    counts=dict(counts),publication=False)
    metadata=freeze()
    seal=key(metadata)
    store.put(seal,metadata)
    def fresh():
        guard()
        current()
        live()
        check(freeze()==metadata and fetch(seal)==metadata,"changed_annotations")
    fresh()
    n=verified(kb,pages,extension)
    print("annotation",seal,"confirmed",n,dict(counts),flush=True)
    return seal,pages,extension,kb,fresh


class Client(cycle.adopted.Native):
    def __init__(self,client,pages,live):
        super().__init__(client,pages[-1]["spec"]["slug"])
        self.pages,self.live=pages,live

    def read(self):
        row=super().read()
        check(row and type(row["version"]) is int and row["version"] in (10,11),"foreign_head")
        return row

    def apply(self,spec,content,n):
        from d2_wiki_revision import MARK
        check(type(n) is int and n==10 and self.calls==0 and spec==self.pages[10]["spec"]
              and spec["slug"]==self.slug and spec["status"]=="draft"
              and content==self.pages[10]["draft"]["content"],"outside_plan")
        self.private()
        self.live()
        self.calls+=1
        response=self.c.session.put(self.page,headers=MARK,json=dict(version=n,status="draft",content=content))
        check(response.status_code==200,"revision_conflict")
        return response.json()


def deliver(client,config,where,sample,pages,journal,kb,live):
    from edition_audit import expected_documents, inventory
    original=expected_documents(client,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    def baseline():
        return cycle.adopted.meter(client),inventory(client,original,config["embedding"],client.guard)
    before=baseline()
    native=Client(client,pages,live)
    def verify():
        live()
        check(native.kb==kb and sample("revision"),"wrong_service")
        native.private()
    verify()
    n=native.read()["version"]
    check(verified(kb,pages,journal)<=n<=11,"unknown_head")
    states=cycle.write_series(pages,journal,native,verify)
    calls=native.calls
    again=cycle.write_series(pages,journal,native,verify)
    check(native.calls==calls==11-n and again==["complete","complete"] and verified(kb,pages,journal)==11
          and baseline()==before,"changed_during_delivery")
    log(where,"verified",versions=11,writes=calls,first=n,states=states,repeat_writes=0,publication=False)


def driver():
    script=old.driver()
    for a,b in (("page.version===10","page.version===job.versions.length"),
                ("job.versions[9]","job.versions.at(-1)"),
                ("filter({hasText:'v10'})","filter({hasText:'v'+job.versions.length})"),
                ("for(const version of [9,8,7,6,5,4,3,2,1])",
                 "for(let version=job.versions.length-1;version>=1;version--)"),
                ("!visible.includes(job.drill)","!visible.includes(job.drill) && job.annotations.every(t=>visible.includes(t))")):
        check(script.count(a)==1,"changed_ui")
        script=script.replace(a,b)
    return script


def browser_job(pages):
    from catalog.services.academic_reading import digest
    from catalog.services.research import worksheet_evidence as ev
    job=old.browser_job(pages[:10])
    body=pages[-1]["draft"]["content"]
    urls=re.findall(r"\]\((https://books\.winstonmo\.com/reader/[^)]+)\)",body)
    check(len(urls)>len(job["links"]) and len(urls)==body.count("]("),"wrong_reader")
    job["links"]=[digest(url) for url in urls]
    job["annotations"]=[ev.NOTICE,"位置只供回读","共引原文与各稿用法"]
    job["versions"].append(digest(body))
    job["lengths"].append(len((job["title"]+"\n\n"+body).encode("utf-16-le"))//2)
    return job


def inspect_vue(where,config,guard,job):
    engine=cycle.vue.history.vue
    with patch.object(engine,"driver",driver):
        browser=engine.Vue(where,config["kb"],guard)
    try:
        check(browser.send("start")["ok"] and browser.send("login")["ok"],"browser_login")
        result=browser.send("wikiDraft",**job)
        state=browser.send("state")["value"]
        v=result.get("value",{})
        check(result["ok"] and v["draft"] and v["notice"] and v["links"]==len(job["links"]) and
              v["readerMatch"] and v["checks"]==[True]*10 and v["active"]==1 and
              v["rows"]==v["automatic"]==11 and v["manual"]==0,"wrong_versions")
        check(state["login"]==1 and state["authStatus"]==200 and all(state["seen"].get(k) for k in
              ("wiki","history")) and not any(state[k] for k in ("external","blocked","refresh","errors","uiErrors")),
              "unexpected_activity")
        log(where,"verified",versions=11,urls=v["links"],notice=v["notice"],draft_badges=v["badge"])
    finally:
        browser.close()


def run(guard,store,args):
    from books.shelf_session import scheduled_pause
    if scheduled_pause():
        raise InterruptedError("operator_hold")
    seal,pages,journal,kb,live = assemble(guard,store,args)
    job = browser_job(pages)
    driver()
    if not (args.deliver or args.vue):
        return
    check((args.deliver or args.vue)==seal,"wrong_plan")
    if args.vue:
        check(verified(kb,pages,journal)==11,"unconfirmed")
    desk.verify_directory(FOLDER)
    where = FOLDER/(("annotation-delivery-" if args.deliver else "annotation-vue-")+str(time.time_ns()))
    where.mkdir(mode=0o700)
    log(where,"selected",seal=seal,directory=where.name)
    print("directory",where.name,flush=True)
    def safe():
        guard()
        if mac_level()!=1:
            raise InterruptedError("pressure")
    reason = scheduled_pause()
    if reason or cycle.resident(guard):
        reason=reason or "resident"
        log(where,"deferred",reason=reason)
        raise InterruptedError(reason)
    safe()
    size = (ROOT/"usage.jsonl").stat().st_size
    program,pin = (cycle.WIKI_BUILD,cycle.WIKI_SHA) if args.deliver else (None,None)
    with active(where,safe,program,pin) as sample:
        safe()
        cycle.adopted.confinement()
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
    log(where,"complete",seal=seal,models=0,versions=11,production=False)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--deliver")
    mode.add_argument("--vue")
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("worksheet-annotation",False,lambda check,store:run(check,store,args)))

"""Compare two real public-source readings on one isolated WeKnora draft. Offline by default."""
from argparse import ArgumentParser
from pathlib import Path
import re
import time
from unittest.mock import patch

from books import worksheet_cycle as cycle, verify_annotated_holds as audit
from corrections.restart import Journal
from d2_bound_service import BASE, FOLDER, ROOT, Pilot, active, check, desk, freeze, log, mac_level, read, sha
from d2_discourse_plan import key
from scholar.edition_trial import StrictProbe, session


def history(kb,pages,journal):
    """Commit to every revision and to a single server page. Only one intent may be unacknowledged."""
    from catalog.services.academic_reading import digest
    spec=pages[0]["spec"]
    head=digest(["continuous-wiki-1",kb,spec])
    owner=None
    confirmed=0
    for i,page in enumerate(pages,1):
        d=page["draft"]
        text,deps=d["content"],d["dependencies"]
        check(page["spec"]==spec and spec["status"]==d["status"]=="draft"
              and d["publication_eligible"] is d["retrieval_eligible"] is False
              and text and d["revision"]==digest([text,deps]) and deps,"invalid_draft")
        head=digest([head,i,digest(text),digest(deps)])
        intent,ack=journal.read(i,"intent"),journal.read(i,"verified")
        expected=dict(page=owner,version=i,projection=head,proof=digest(deps))
        if intent is not None:
            check(confirmed==i-1 and intent==expected,"out_of_order")
        if ack is not None:
            owner=owner or ack["page"]
            check(intent and owner and ack==dict(expected,page=owner),"missing_intent_or_changed_page")
            confirmed=i
    check(all(journal.read(len(pages)+1,k) is None for k in ("intent","verified")),"unknown_version")
    return confirmed


def assemble(watch,store,args):
    import compiled_sources_desk as ui, increment_desk as desk_reader
    from catalog.services.research import (worksheet_increment as change, annotated_holds as holds,
                                           worksheet_evidence as evidence, reading_attribution)
    from catalog.services.retrieval import wiki_delivery, wiki_updates
    from resource_cycle import inactive
    from d2_ordered_native import folder
    check(inactive() and not cycle.resident(watch) and sha(cycle.WIKI_BUILD)==cycle.WIKI_SHA,"not_idle")
    cycle.adopted.confinement()
    plan,items,access,receipt,current=cycle.shelf_step.prepare(watch,store,args)
    check(type(args.book) is int and 1<=args.book<=len(items),"outside_shelf")
    item=items[args.book-1]
    check(item["access"]=="public","not_public")
    ed=item["edition"]
    kb=cycle.adopted.target()
    state=ui.heads()
    now=desk.last(BASE/ui.STATUS)
    latest=ui.artifact(now["checkpoint"])
    ui.validate(latest,state,ui.active_generation(),ui.signature())
    check(latest["heads"]==[plan[k] for k in ("source","knowledge","layout")],"unlinked")
    recent=desk_reader.recent(BASE/ui.STATUS,6)
    previous=next((h for h in recent[1:] if h["checkpoint"]==args.baseline),None)
    check(previous and recent[0]==now,"unknown_baseline")
    scope={ed:item["revision"]}
    known=desk_reader.previous(previous,latest,scope)
    before=ui.artifact(args.baseline)
    inventory=ui.artifact(args.inventory)
    check(inventory["source"]==args.after and inventory["version"]==evidence.VERSION
          and inventory["knowledge"]==plan["knowledge"] and inventory["layout"]==plan["layout"]
          and inventory["counts"]["editions"]==len(items)==58 and inventory["models"]==0
          and inventory["publication"] is False and inventory["delivered"] is False,"wrong_inventory")
    eligible=ui.eligible(state)
    _,groups=ui.scoped(latest,scope,eligible,watch)
    _,old=ui.scoped(before,scope,set(known),watch)
    check(old.items()<=groups.items() and old and groups.keys()-known.keys()==groups.keys()-old.keys(),
          "older_scope_changed")

    def live():
        current()
        generation=ui.active_generation()
        check(ui.heads()==state and desk.last(BASE/ui.STATUS)==now and generation
              and str(generation.pk)==latest["generation"] and cycle.adopted.target()==kb,
              "stale_delivery")

    def open_book(record,selected):
        part=ui.artifact(record["books"][ed])
        check(part["edition"]==ed and part["ordinal"]==args.book,"wrong_book")
        book,records,queue,title=cycle.knowledge.reopen(item,access,part,watch)
        findings=reading_attribution.assess(book,part,records,ui.artifact,watch)
        check(selected.keys()<=reading_attribution.eligible(eligible,findings),"withdrawn")
        sheets={}
        for sheet in evidence.wiki.pages(book,records,queue,title,watch):
            pid=sheet.spec["page_metadata"]["projection"]
            check(pid not in sheets,"duplicate_group")
            sheets[pid]=sheet
        return book,records,findings,sheets

    former=open_book(ui.artifact(before["heads"][0]),old)
    today=open_book(receipt,groups)
    check(former[0].snapshot==today[0].snapshot and set(former[2])<=today[2].keys()
          and all(today[2][uid]==f for uid,f in former[2].items())
          and {v["id"] for v in former[1]}<={v["id"] for v in today[1]},"rewritten_inputs")
    added=groups.keys()-old.keys()
    check(added,"no_increment")
    # Require an unambiguous, already started section group, not an arbitrary index of a list.
    changed=[pid for pid,sheet in today[3].items() if sheet.blocks.keys() & added]
    prior=ui.artifact(cycle.vue.AUDIT)["series"]
    check(len(changed)==1 and changed[0] in former[3] and changed[0] not in
          {p["projection"] for p in prior},"ambiguous_or_protected_sheet")
    pid=changed[0]

    def bind(data,selected):
        book,rows,findings,sheets=data
        sheet=sheets[pid]
        wanted=sheet.blocks.keys() & selected.keys()
        records=[r for r in rows if any(e["unit"]["id"] in sheet.blocks for e in r["entries"])]
        for r in records:
            for entry in r["entries"]:
                uid=entry["unit"]["id"]
                if uid in wanted:
                    check(selected[uid]["evidence"]==[[p["ref"]["id"],p["role"]] for p in entry["selected"]],
                          "different_lookup")
        projection=evidence.project(book,records,sheet,findings,selected.keys(),watch)
        check(projection.scope.keys()==wanted,"different_authority")
        expected=inventory["projections"][pid] if data is today else key(projection.page)
        return holds.AnnotatedHolds(book,records,sheet,findings,selected.keys(),watch,live,expected=expected)

    first,last=bind(former,old),bind(today,groups)
    pages,results=change.compare(first,last,watch,live,audit.positions)
    check(last.original.scope.keys()-first.original.scope.keys()==added,"missing_arrivals")
    check(len(pages)==6 and pages[0]["spec"]["slug"]=="stl-d2-auto-"+pid[:24],"unexpected_target")
    programs=(change,holds,evidence,evidence.scope,evidence.wiki,reading_attribution,
              cycle,cycle.knowledge,ui,desk_reader,audit,wiki_delivery,wiki_updates)
    metadata=dict(version=change.VERSION,edition=args.book,selection=pid,baseline=args.baseline,
                  receipt=args.after,inventory=args.inventory,lookup=now["checkpoint"],target=key(kb),stages=list(map(key,pages)),
                  results=results,program=sha(Path(__file__)),code=[sha(Path(m.__file__)) for m in programs],
                  binary=cycle.WIKI_SHA,production=False,academic_acceptance=None)
    seal=key(metadata)
    store.put(seal,metadata)
    check(ui.artifact(seal)==metadata,"unsealed")
    home=folder({"series":[{"projection":pid}]})
    journal=Journal(home)
    def fresh():
        live()
        check([key(p) for p in pages]==metadata["stages"] and ui.artifact(seal)==metadata
              and sha(Path(__file__))==metadata["program"],"changed_intent")
    fresh()
    n=history(kb,pages,journal)
    print("increment-plan",seal,"confirmed",n,"new",len(added),"versions",
          [(s["visible"],s["links"],s["bytes"]) for s in results["stages"]],flush=True)
    return seal,pages,journal,kb,fresh


class MissedAcknowledgement(Exception):
    """Raised after the native write and full read-back, before appending one local acknowledgement."""


class Boundary:
    def __init__(self,journal):
        self.journal=journal

    def read(self,i,kind):
        return self.journal.read(i,kind)

    def put(self,i,kind,value):
        if (i,kind)==(4,"verified"):
            check(self.read(i,"intent") is not None and self.read(i,kind) is None,"wrong_interruption")
            raise MissedAcknowledgement
        self.journal.put(i,kind,value)


class Client(cycle.adopted.Native):
    def __init__(self,client,pages,current):
        super().__init__(client,pages[0]["spec"]["slug"])
        self.pages,self.current=pages,current

    def apply(self,spec,content,n):
        from d2_wiki_revision import MARK
        check(type(n) is int and 0<=n<len(self.pages) and spec==self.pages[n]["spec"]
              and spec["status"]=="draft" and spec["slug"]==self.slug
              and content==self.pages[n]["draft"]["content"],"outside_plan")
        self.private()
        self.current()
        self.calls+=1
        if n:
            r=self.c.session.put(self.page,headers=MARK,json=dict(version=n,status="draft",content=content))
            check(r.status_code==200,"revision_conflict")
        else:
            r=self.c.session.post(self.base,headers=MARK,json=dict(spec,content=content))
            check(r.status_code==201,"new_draft")
        return r.json()


def transition(kb,pages,journal,native,fresh):
    """The same append-only journal handles both a controlled break and a real interrupted process."""
    fresh()
    confirmed=history(kb,pages,journal)
    head=native.read()
    n=0 if head is None else head["version"]
    check(type(n) is int and confirmed<=n<=min(confirmed+1,len(pages)) and
          (n==confirmed or journal.read(n,"intent") is not None),"unknown_remote_state")
    interrupted=False
    states=[]
    if n<4:
        try:
            cycle.write_series(pages,Boundary(journal),native,fresh)
        except MissedAcknowledgement:
            interrupted=True
            check(history(kb,pages,journal)==3 and native.read()["version"]==4,"wrong_boundary")
            # Reopen the on-disk files, without trusting an in-memory acknowledgement.
            journal=Journal(journal.home)
            check(journal.read(4,"intent") and journal.read(4,"verified") is None,"wrong_ack")
        else:
            raise RuntimeError("missed_interruption")
    states.extend(cycle.write_series(pages,journal,native,fresh))
    check("recovered" in states or not interrupted,"missing_recovery")
    writes=native.calls
    again=cycle.write_series(pages,journal,native,fresh)
    check(writes==native.calls==len(pages)-n and again==["complete","complete"]
          and history(kb,pages,journal)==len(pages),"not_idempotent")
    fresh()
    return dict(first=n,writes=writes,interrupted=interrupted,recovered=states.count("recovered"),
                repeat_writes=0,confirmed=len(pages))


def deliver(client,config,where,sample,pages,journal,kb,live):
    from edition_audit import expected_documents, inventory
    expected=expected_documents(client,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    def inventory_now():
        return cycle.adopted.meter(client),inventory(client,expected,config["embedding"],client.guard)
    before=inventory_now()
    native=Client(client,pages,live)
    def current():
        live()
        check(native.kb==kb and sample("revision"),"wrong_service")
        native.private()
    outcome=transition(kb,pages,journal,native,current)
    check(inventory_now()==before,"changed_inventory_or_usage")
    log(where,"verified",**outcome,versions=len(pages),publication=False)


def driver():
    # Keep the established in-memory browser, only allow GET/HEAD and one login to the same origin.
    script=cycle.vue.driver()
    for old,new in (("page.version===2","page.version===job.versions.length"),
                    ("hash(page.content)===job.versions[1]","hash(page.content)===job.versions.at(-1)"),
                    ("filter({hasText:'v2'})","filter({hasText:'v'+job.versions.length})"),
                    ("for(const version of [1])","for(let version=job.versions.length-1;version>=1;version--)"),
                    ("job.firstLength","job.lengths[version-1]"),
                    ("const notice=(await body.innerText()).includes('未经学术审核')",
                     "const visible=await body.innerText();const notice=job.notices.every(t=>visible.includes(t))"
                     " && !job.drill.some(t=>visible.includes(t))"),
                    ("checks.push(text.startsWith(prefix)","checks.push(job.drill.every((t,i)=>"
                     "text.includes(t)===(version===i+3)) && text.startsWith(prefix)")):
        check(script.count(old)==1,"changed_selector")
        script=script.replace(old,new)
    return script


def browser_job(pages):
    from catalog.services.academic_reading import digest
    from catalog.services.research import worksheet_evidence as ev,worksheet_increment as change
    title=pages[0]["spec"]["title"]
    bodies=[p["draft"]["content"] for p in pages]
    links=[]
    for text in bodies:
        urls=re.findall(r"\]\((https://books\.winstonmo\.com/reader/[^)]+)\)",text)
        check(urls and len(urls)==text.count("](")==text.count("https://"),"wrong_link")
        links.append([digest(u) for u in urls])
    notices=["未经学术审核","发言者待核"]
    for label in (ev.NOTICE,ev.worksheet_review.NOTICE,"位置只供回读","共引原文与各稿用法"):
        if label in bodies[-1]:
            notices.append(label)
    lengths=[len((title+"\n\n"+s).encode("utf-16-le"))//2 for s in bodies]
    check(len(pages)==6 and links[1]==links[5] and len(links[1])>len(links[0])
          and all(a!=b for a,b in zip(lengths,lengths[1:])),"changed_history")
    return dict(slug=pages[0]["spec"]["slug"],title=title,versions=list(map(digest,bodies)),
                lengths=lengths,links=links[-1],notices=notices,drill=list(change.DRILL))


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
              v["readerMatch"] and v["checks"]==[True]*5 and v["active"]==1 and
              v["rows"]==v["automatic"]==6 and v["manual"]==0,"wrong_history")
        check(state["login"]==1 and state["authStatus"]==200 and all(state["seen"].get(k) for k in
              ("wiki","history")) and not any(state[k] for k in ("external","blocked","refresh","errors","uiErrors")),
              "unexpected_activity")
        log(where,"verified",versions=6,urls=v["links"],notice=v["notice"],draft_badges=v["badge"])
    finally:
        browser.close()


def run(guard,store,args):
    from books.shelf_session import scheduled_pause
    if scheduled_pause():
        raise InterruptedError("operator_hold")
    seal,pages,journal,kb,live=assemble(guard,store,args)
    job=browser_job(pages)
    driver()
    if not (args.deliver or args.vue):
        return
    check((args.deliver or args.vue)==seal,"wrong_selection")
    selection=journal.home/"increment-selection.json"
    check(not selection.is_symlink(),"invalid_selection")
    if not selection.exists():
        check(args.deliver and not any(journal.home.iterdir()),"occupied_slot")
        freeze(selection,dict(seal=seal))
    check(read(selection)==dict(seal=seal),"changed_selection")
    if args.vue:
        check(history(kb,pages,journal)==6,"unconfirmed")
    desk.verify_directory(FOLDER)
    mode="delivery" if args.deliver else "vue"
    where=FOLDER/("increment-"+mode+"-"+str(time.time_ns()))
    where.mkdir(mode=0o700)
    log(where,"selected",seal=seal,directory=where.name)
    def normal():
        guard()
        if mac_level()!=1:
            raise InterruptedError("pressure")
    normal()
    if scheduled_pause() or cycle.resident(guard):
        raise InterruptedError("not_idle")
    size=(ROOT/"usage.jsonl").stat().st_size
    program,pin=(cycle.WIKI_BUILD,cycle.WIKI_SHA) if args.deliver else (None,None)
    with active(where,normal,program,pin) as sample:
        normal()
        cycle.adopted.confinement()
        live()
        config=read(ROOT/"kb.json")
        original=read(ROOT/"phase3-20261224/receipt.json")
        check(original["kb"]==config["kb"],"different_scope")
        if args.deliver:
            client=Pilot(config,original["bindings"],normal)
            try:
                client.login(ROOT/"admin.json",config)
                log(where,"login",normal=True)
                deliver(client,config,where,sample,pages,journal,kb,live)
            finally:
                client.close()
        else:
            inspect_vue(where,config,normal,job)
        live()
        check(sample("final") and (ROOT/"usage.jsonl").stat().st_size==size,"activity")
    log(where,"complete",seal=seal,models=0,versions=6,production=False)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--baseline",required=True)
    cli.add_argument("--inventory",required=True)
    cli.add_argument("--book",type=int,required=True)
    mode=cli.add_mutually_exclusive_group()
    mode.add_argument("--deliver")
    mode.add_argument("--vue")
    cli.set_defaults(resume=None)
    args=cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("worksheet-increment",False,lambda check,store:run(check,store,args)))

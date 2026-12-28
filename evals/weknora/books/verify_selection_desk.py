"""Check the Mac unmasked reading sheet against the separate authorized selection service."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from d2_four import summary
from scholar import current_routes
from scholar.edition_trial import StrictProbe, session, sha, key, valid


def compare(book,answer,wanted,roles,labels,stats):
    valid(answer["selection"]==wanted["selection"]["id"] and answer["publication"] is False
          and answer["academicAcceptance"] is None,"changed_selection")
    matches = wanted["matches"]
    refs = wanted["originals"]
    expected = {u["unit"]:u["evidence"] for u in wanted["units"]}
    actual = {d["id"]:d["evidence"] for d in answer["drafts"]}
    valid(len(actual)==len(answer["drafts"]) and expected.keys()==actual.keys(),"changed_drafts")
    for uid,parts in actual.items():
        for p,e in zip(parts,expected[uid],strict=True):
            pid = e["excerpt"]
            relation = labels[matches[pid]["relation"]] if e["selected"] else "同稿其他引据"
            valid(pid==p["id"] and p["role"]==roles[e["role"]] and p["relation"]==relation,"wrong_use")
            proof = refs[pid]
            stats.update(uses=1,other=int(not e["selected"]),multi_page=int(len(p["pieces"])>1))
            for part,s,txt in zip(p["pieces"],proof["segments"],book.verify(proof),strict=True):
                valid(part["text"]==txt and part["target"]==dict(asset=proof["asset"],
                      revision=proof["rev"],page=s["page_number"]) and
                      part["start"]==s["start"] and part["end"]==s["end"],"incorrect_page")
                stats["pieces"]+=1
    stats.update(editions=1,empty=int(not actual),multiple=int(len(actual)>1),drafts=len(actual))


def run(check,store,source):
    from django.contrib.auth import get_user_model
    from django.db import connection
    import research_desk as app
    import selection_desk as ui
    from catalog.services import academic_reading as ar
    from catalog.services.research import selection_readings as service
    from catalog.services.research.book_review import ROLES
    from catalog.services.research.result_readings import ResultReadings

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        valid(c.fetchone()[0]=="on","read_only_required")
    root = Path(app.__file__).parent
    def code():
        return [sha(Path(path)) for path in (__file__,app.__file__,ui.__file__,service.__file__,
                root/"Sources/ArgumentReading.swift",root/"build.py",root/"book_review_desk.py")]
    start = code()
    watch,budget = current_routes.limited(store,check)
    g,admin,items,access,view,current,identity,partition,_,graph = current_routes.prepare(
        watch,store,source,with_graph=True)
    reader = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    indexed = ResultReadings(admin,g,view,graph,watch)
    by_book = defaultdict(list)
    for pid,ids in indexed.by_excerpt.items():
        ref = view.positions[pid]["proof"]
        roles = {role for uid in ids for p,role in graph.links[uid].evidence if p==pid}
        by_book[ref["edition"]].append((-int(len(ref["segments"])>1),-len(roles),-len(ids),pid))
    def reject(user,request):
        try:
            app.serve(user,request)
        except (PermissionError,ValueError):
            return
        raise ValueError("request_accepted")
    elapsed,receipts,stats = [],[],Counter()
    original = ui.guard
    def task_guard():
        gate = original()
        def condition(force=False):
            watch()
            gate(force)
        return condition
    for n,item in enumerate(items,1):
        current()
        book = ar.authorized_volume(item,access,watch,raw_only=True)
        ed = item["edition"]
        if by_book[ed]:
            pid = min(by_book[ed])[-1]
            proof = view.positions[pid]["proof"]
            segment = next(s for s in reversed(proof["segments"]) if
                           book.pages[s["page_number"]-1].text[s["start"]:s["end"]].strip())
            number = segment["page_number"]
            a = next(i for i in range(segment["start"],segment["end"])
                     if book.pages[number-1].text[i].strip())
            stats.update(cross_page_start=int(len(proof["segments"])>1),with_source=1)
        else:
            number,a = next((page.number,i) for page in book.pages for i,c in enumerate(page.text) if c.strip())
        page = book.pages[number-1]
        chosen = book.evidence([(number,a,a+1)])
        seed = dict(edition=ed,revision=item["rev"],stamp=item["revision"],page=number,
                    checksum=page.checksum,start=a,end=a+1)
        request = dict(op="researchDesk",selectionUses=seed)
        wanted, = service.selection_links(admin,g,partition,graph,item,[chosen],watch)
        with patch.object(ui,"guard",task_guard):
            if n==1:
                reject(reader,request)
                reject(admin,dict(request,decision="publish"))
                reject(admin,dict(request,selectionUses={"index":1,"id":"masked"}))
                for field in ("revision","stamp","checksum"):
                    reject(admin,dict(request,selectionUses=dict(seed,**{field:"stale"})))
                stats.update(rejected=6)
            begin = monotonic()
            answer = app.serve(admin,request)
            elapsed.append(round((monotonic()-begin)*1000,2))
        compare(book,answer,wanted,ROLES,ui.RELATIONS,stats)
        receipts.append(key(answer))
        del book
        if n%4==0:
            budget.measure(n,"desk-selection")
            print("verified",n,flush=True)
    current()
    valid(stats["editions"]==len(items)==58 and stats["with_source"]+stats["empty"]==58
          and code()==start and current_routes.fingerprint(view)==identity["routes"],"incomplete_desk")
    report = dict(source=source,scope=key(identity),responses=key(receipts),code=start,counts=dict(stats),
                  model_calls=0,published=False,academic_acceptance=None)
    stamp = key(report)
    store.put(stamp,report)
    valid(store.get(stamp)==report,"lost_receipt")
    print("selection",stamp,dict(stats),"handler_ms",summary(elapsed),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("source")
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("selection-desk",False,
                     lambda check,store:run(check,store,args.source)))

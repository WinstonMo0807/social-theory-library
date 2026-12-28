"""Pre-register every previously outlined question. No prior model answer is shown to the rereader."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import sleep

from d2_chapter_dialogue import volumes, BATCH, INVENTORY
from d2_chapter_sequence import BASE, MODEL, Reader, guarded, safe, sha, key, freeze, locked, valid
from d2_continuous_clauses import AUDIT, FOLDER, LEDGER, SEAL
from d2_transition_scan import OLD
from d2_work import desk

ROOT = BASE/"inquiry-2"
FIRST = "fcb5e0fc63002e2755025ce937996a0b2a0c27cac12c92797866f7df94d9fe78"


def protocol():
    from catalog.services.retrieval import chapter_inquiry as iq, chapter_dialogue, section_recall, wiki_match
    modules = (iq,iq.focus,iq.focus.cn,iq.focus.cr,iq.review,chapter_dialogue,section_recall,wiki_match,iq.clauses)
    return dict(files=[sha(Path(m.__file__)) for m in modules], model=MODEL, source=OLD,
                ledger=LEDGER, initial=SEAL, scope=AUDIT, inventory=INVENTORY, batch=BATCH)


def sources(check,store):
    from catalog.services.retrieval import chapter_inquiry as iq
    desk.verify_directory(FOLDER)
    audit = locked(FOLDER/"audit.json",AUDIT)
    ledger = locked(FOLDER/"ledger.json",LEDGER)
    focus = locked(FOLDER/"focus.json",audit["focus"])
    plans = locked(FOLDER/"plan.json",SEAL)
    valid(ledger["plan"]==SEAL and audit["ledger"]==LEDGER and focus["roles"]==ledger["replies"]
          and focus["protocol"]==sha(Path(iq.focus.__file__)) and
          focus["bind"]==sha(Path(iq.focus.cn.__file__)) and focus["state"]=="unreviewed" and
          plans["model"]==MODEL==focus["model"],"changed")
    def fetch(handle,seal):
        check()
        data = store.get(handle)
        valid(data and key(data)==seal,"missing_receipt")
        return data
    for n,book,lines,_,current,_ in volumes(check,store,OLD):
        window = iq.ClauseRange(book,lines,check)
        saved = plans["books"][str(n)]
        receipt = focus["books"][str(n)]
        probes = list(window.probes(saved,receipt,MODEL,fetch,check))
        current()
        yield n,window,probes,current
        current()


def identity(window,probes):
    items = [dict(key=q.key,source=q.source,input=window.request(q,MODEL)[0],
                  selection=key(vars(q)),previous=q.old_state) for q in probes]
    return dict(snapshot=window.book.snapshot,selection=window.seal,
                questions=items,edition=window.book.source["edition"])


def prepare(check,store):
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    spec,stats,requests = {},Counter(),set()
    for n,w,probes,current in sources(check,store):
        entry = identity(w,probes)
        for q in probes:
            stats.update(sentences=len(q.original),questions=1,alternatives=q.candidates,
                         other=len(q.outside),with_other=int(bool(q.outside)),with_risk=int(bool(q.risks)),
                         considered_risk=int(bool(set(q.outside)&w.risk)),blank=int(not q.question.strip()))
            stats[q.old_state]+=1
        stats.update(scope=len(w.lines),units=len({l.unit for l in w.lines}))
        requests.update(x["input"] for x in entry["questions"])
        spec[str(n)] = entry
        current()
    valid(stats["questions"]==len(requests)==33 and stats["sentences"]==538 and
          stats["scope"]==1493 and stats["units"]==8 and len(spec)==4,"missing")
    desk.verify_directory(BASE/"inquiry-1")
    prior = locked(BASE/"inquiry-1"/"plan.json",FIRST)
    def selections(entry):
        return [entry["selection"],entry["snapshot"],entry["edition"],
                [{k:v for k,v in x.items() if k!="input"} for x in entry["questions"]]]
    valid(prior["counts"]==dict(stats) and spec.keys()==prior["books"].keys() and
          all(selections(data)==selections(prior["books"][n]) for n,data in spec.items()),"resampling")
    seal = dict(protocol=protocol(),books=spec,counts=dict(stats),prior=FIRST)
    print("plan",freeze(ROOT/"plan.json",seal),dict(stats),flush=True)


def run(check,store,args):
    if not args.plan:
        valid(not args.batches,"freeze_first")
        return prepare(check,store)
    desk.verify_directory(ROOT)
    spec = locked(ROOT/"plan.json",args.plan)
    valid(spec["protocol"]==protocol(),"changed_protocol")
    reader = Reader(check,store,args.batches)
    records,stats = {},Counter()
    try:
        for n,w,probes,current in sources(check,store):
            valid(spec["books"][str(n)]==identity(w,probes),"source")
            entries = []
            for probe in probes:
                current()
                handle,prompt,data,shape,limit = w.request(probe,MODEL)
                # A truncated response must not silently turn into an empty scholarly judgment.
                raw = reader.ask("inquiry",handle,prompt,data,shape,current,limit)
                if raw is None:
                    print("deferred",33-stats["bound"],flush=True)
                    return
                v = w.bind(probe,MODEL,raw)
                entries.append([handle,key(raw),key(v)])
                stats.update(bound=1,quotes=len(v["proofs"]),remote=sum(p["remote"] for p in v["proofs"]))
                stats[v["status"]]+=1
                current()
                if not stats["bound"]%4:
                    sleep(.25)
            records[str(n)] = entries
            print("verified",n,dict(stats),flush=True)
    finally:
        reader.finish()
    valid(records.keys()==spec["books"].keys() and stats["bound"]==33,"omitted")
    current()
    report = dict(plan=args.plan,books=records,counts=dict(stats),state="private_review")
    print("answers",freeze(ROOT/"answers.json",report),dict(stats),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("plan",nargs="?")
    parser.add_argument("--batches",type=int,choices=range(10),default=0)
    args = parser.parse_args()
    safe(lambda:guarded("inquiry",lambda check,store:run(check,store,args)))

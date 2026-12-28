"""Local argument-note trial. Export only an immutable private review packet."""
import argparse
from collections import Counter
from pathlib import Path

from d2_dense import locked
from d2_discourse_plan import MODEL, PILOT, ROOT, guarded
from d2_discourse import Reader, pilot
from d2_prefix import safe
from d2_unseen import BASE, key, valid, freeze, shelf, sha
from d2_work import volume


def check_projection(dn,book,plan,pair,readings,answer,check):
    from catalog.services.academic_reading import digest
    note=dn.inspect_note(book,plan,pair,readings,MODEL,answer)
    def view(*removed):
        return dn.project(book,plan,pair,readings,MODEL,answer,withdrawn=removed,inspect_rejected=True)
    graph=view()
    stats=Counter()
    if "unit" in note:
        unit=note["unit"]
        block,=[
            r for r in graph.collection(kind="wiki_block") if r["about"]==unit["id"]]
        valid(not graph.collection(kind="reading_lead") and
              all(not v["retrieval_eligible"] and not v["publication_eligible"]
                  for v in graph.nodes.values()),"unreviewed lead")
        for j,row in enumerate(graph.collection(kind="discourse")+[unit]):
            if j%4==0:
                check()
            rid=row.get("proof",row["id"])
            missing=view(rid)
            valid(not missing.backlinks(rid) and unit["id"] not in missing.nodes and
                  block["id"] not in missing.nodes and
                  missing.nodes.keys()==graph.nodes.keys()-graph.affected([rid]),"dangling link")
            stats["withdrawals"]+=1
        valid(graph.nodes==view().nodes,"restore")
        stats["sources"]=len(unit["evidence"])
        stats["candidate"]=1
        stats.update(v["role"] for v in unit["evidence"])
        stats.update(unit["review_flags"])
    else:
        stats["held"]=1
        if "rejected" in note:
            stats[note["rejected"]]+=1
    return dict(note=digest(note),graph=digest(graph.nodes)),stats


def trial(reader,stamp,verify):
    from catalog.services.retrieval import discourse_notes as dn
    from catalog.services.academic_links import vocabulary
    check,store=reader.check,reader.store
    saved=locked(ROOT/"pilot.json",stamp)
    report=locked(ROOT/"plan.json",saved["plan"])
    pilot(Reader(check,store,0),report,saved["plan"],verify=True)
    items,access,scope=shelf(check)
    stats=Counter()
    blocks=[]
    for n in PILOT:
        item=items[n-1]
        book,plan=volume(item,access,store,check,scope)
        readings=[]
        pair=[]
        for k,i,handle,signature in saved["receipts"]:
            if k==n:
                row=store.get(handle)
                valid(key(row)==signature,"receipt")
                pair.append(i)
                readings.append(row)
        source={k:item[k] for k in ("edition","asset","work","rev","revision","scope","access")}
        body,schema,handle,_=dn.prepare(book,plan,pair,readings,MODEL)
        answer=reader.ask("discourse-note",handle,dn.SYSTEM,body,schema,scope,limit=430)
        valid(answer,"not completed")
        try:
            signs,counts=check_projection(dn,book,plan,pair,readings,answer,check)
        except ValueError:
            store.event("discourse-note",handle,"held")
            raise
        scope()
        blocks.append(dict(source=source,readings=readings,pair=pair,answer=answer,**signs))
        stats.update(counts)
        print("note",n,dict(counts),flush=True)
    valid(key(vocabulary({v["work"] for v in items}))==saved["lexicon"],"lexicon changed")
    scope()
    packet=dict(version=dn.VERSION,model=MODEL,pilot=stamp,lexicon=saved["lexicon"],
                scope={v["edition"]:v["revision"] for v in items},works=sorted({v["work"] for v in items}),
                blocks=blocks,stats=dict(stats),human_review=None,code=sha(Path(dn.__file__)))
    path=BASE/"discourse-review-1.json"
    valid(not verify or path.exists(),"not sealed")
    print("notes",freeze(path,packet),dict(stats),flush=True)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("pilot")
    cli.add_argument("--verify",action="store_true")
    args=cli.parse_args()
    def execute(check,store):
        reader=Reader(check,store,0 if args.verify else 1)
        try:
            trial(reader,args.pilot,args.verify)
        finally:
            reader.finish()
    guarded("discourse-notes",execute)


if __name__=="__main__":
    safe(main)

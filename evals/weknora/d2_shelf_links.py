"""Read the entire Standard snapshot after rollback. Use it to reconstruct current working citations.

One edition in memory. No model, writes to upstream, transcriptions in receipts or production flags.
"""
from collections import Counter
from pathlib import Path
import time

import d2_shelf_online as online
from d2_bound_service import BASE,ROOT,FOLDER,NAME,read,check,run,log,freeze,sha,safe,binding
from d2_bound_online import PIN,require_fields,get,rowfields
from d2_shelf_scope import meter,confinement
from d2_shelf_packets import bp


def verify_window(row,header,kb,doc,book,windows,offsets):
    from catalog.services.academic_reading import digest
    i=row["chunk_index"]
    check(type(i) is int and 0<=i<len(windows),"position")
    k,n,a,b,anchor,checksum,model_input=windows[i]
    page=book.pages[n-1]
    body=page.text[a:b]
    check(0<=a<b<=len(page.text) and digest(body)==checksum,"changed_text")
    pos=dict(Window=k,Anchor=anchor,Checksum=checksum,InputHash=model_input,Ordinal=i,
             Offset=offsets[n-1]+a,Segments=[dict(Page=n,Label=page.label,PageID=page.key,
             PageHash=page.checksum,Start=a,End=b,Checksum=checksum)])
    expected=rowfields(kb,doc,header,dict(Position=pos,Fragments=[body],
        Previous=windows[i-1][0] if i else "",Next=windows[i+1][0] if i+1<len(windows) else ""),True)
    require_fields(row,expected,"replay")


def review(c,config,a,it,docs,proof,origins,wording,authorize,check_scope):
    import context_desk as desk
    from readonly import g
    from catalog.services.academic_reading import digest,authorized_volume
    from catalog.services.retrieval import page_witness as witness
    from catalog.services.retrieval.edition_links import WorkingLinks
    from catalog.services.retrieval.locators import current_source_locators
    from catalog.services.retrieval.compiled_evidence import identity
    def load(ptr):
        return desk.artifact(ptr["key"],ptr["body"])
    ed=it["edition"]
    def current():
        check_scope()
        authorize(it)
        check(bp.plans.snapshot(g,it)==info,"generation_changed")
    plan=load(docs["books"][ed])
    info=plan["info"]
    check(identity(plan)==docs["books"][ed]["body"] and plan["source_complete"] and
          a["document"]==info["document"] and a["access"]==it["access"],"stale")
    current()
    target=a["binding"]
    check(target==binding(c,config,target["name"]),"integrity")
    book=authorized_volume(it,[it["access"]],c.guard,raw_only=True)
    src=info["source"]
    check(all(it[k]==v for k,v in src.items()),"header")
    header=dict(Document=info["document"],Work=src["work"],Edition=ed,Asset=src["asset"],
                Revision=src["rev"],Publication=src["revision"],Access=src["access"],TextHash=info["text_hash"],
                FileHash=book.source["asset_hash"],Model=info["model"],Count=info["expected"])
    size=online.doc_state(c,a,header,it["title"],True)
    pack=load(origins["books"][ed])
    rows=load(wording["books"][ed])["rows"]
    keys=sorted(pack["anchors"])
    locs={}
    for i in range(0,len(keys),64):
        c.guard()
        locs.update(current_source_locators([dict(anchor_id=k) for k in keys[i:i+64]],[it["access"]]))
    check(set(keys)==locs.keys(),"anchors")
    view=witness.PageProjection(pack,rows,book,locs,c.guard)
    doc=online.document(a)
    kb=target["kb"]
    graph=WorkingLinks(book,header,kb,pack["anchors"],c.guard)
    windows=[r for group in plan["groups"] for r in group["rows"]]
    check(len({r[0] for r in windows})==len(windows)==a["count"]==info["expected"],"missing_windows")
    offsets=[]
    cursor=0
    for p in book.pages:
        offsets.append(cursor)
        cursor+=len(p.text)+1
    for page in range(1,(len(windows)+95)//96+1):
        if page%8==1:
            current()
        batch=get(c,"chunks/"+doc,page=page,page_size=96)
        check(batch["total"]==len(windows) and batch["page"]==page and batch["data"],"page_changed")
        for row in batch["data"]:
            verify_window(row,header,kb,doc,book,windows,offsets)
            graph.add(row)
        time.sleep(.035)
    current()
    check(len(graph.ordinal)==len(windows) and graph.slices.keys()==locs.keys(),"partial")
    stamps={}
    roles=0
    for node in view.graph.collection(kind="wiki_block"):
        c.guard()
        key=node["id"]
        note=witness.sheet(view,key,locs)
        graph.attach(note)
        roles+=sum(len(x["roles"]) for x in note["sources"].values())
        stamps[key]=digest(note)
    check(digest(stamps)==proof["books"][ed] and len(stamps)==len(rows),"draft_revision")
    current()
    links=0
    for anchor,windows_for_anchor in graph.by_anchor.items():
        expected=view.backlinks(anchor)
        for chunk in windows_for_anchor:
            check(graph.neighbors(chunk=chunk)==expected and
                  all(chunk in graph.neighbors(note=k) for k in expected),"reverse")
            links+=len(expected)
    current()
    check(links==sum(map(len,graph.by_block.values())) and target==binding(c,config,target["name"]),"coverage")
    return dict(rows=len(windows),notes=len(stamps),roles=roles,anchors=len(locs),links=links,books=1,size=size)


def exercise(c,config,folder,sample):
    from readonly import g
    from theory_jobs import Archive
    from d2_model_probe import usage
    from edition_audit import expected_documents,inventory
    import context_desk as desk
    import proof_desk
    from catalog.services.retrieval import page_witness as w,edition_proofs as ep
    before=meter(c)
    offset=(ROOT/"usage.jsonl").stat().st_size
    old=expected_documents(c,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    original=inventory(c,old,config["embedding"],c.guard)
    proof=desk.artifact(proof_desk.INDEX)
    origins=desk.artifact(proof["input"])
    wording=desk.artifact(origins["wording"])
    check(proof["scope"]==origins["scope"]==wording["scope"]==bp.SHA and origins["edition"]==bp.MANIFEST and
          proof["code"]==sha(Path(w.__file__)) and origins["code"]==[sha(Path(m.__file__)) for m in
          (ep,ep.wording,ep.wording.speech,ep.wording.context_names)],"proof")
    pilot_path=FOLDER/"public-packets.json"
    check(sha(pilot_path)==PIN,"pilot")
    approvals=[dict(read(pilot_path),access="public")]+online.checked()
    with Archive(BASE/"artifacts") as store:
        conf,docs,ordered,authorize=online.sp.scope(c.guard,store)
        items,access,refresh=bp.shelf(c.guard)
        pilot=bp.selected(items)
        def allowed(item):
            confinement()
            if item==pilot:
                refresh()
                check(item["access"]=="public" and item["access"] in access,"withdrawal")
            else:
                authorize(item)
        check(approvals[0]["binding"]==binding(c,config,NAME),"pilot_scope")
        totals=Counter()
        start=time.monotonic()
        for num,(a,it) in enumerate(zip(approvals,[pilot]+ordered,strict=True),1):
            if num>1:
                file=online.DONE/(a["document"]+".json")
                receipt=read(file)
                check(not file.is_symlink() and receipt["source"]==online.PACKETS and
                      receipt["document"]==online.document(a) and receipt["count"]==a["count"] and
                      a["binding"]==conf["targets"][it["access"]],"seal")
            record=review(c,config,a,it,docs,proof,origins,wording,allowed,refresh)
            if num>1:
                check(receipt["size"]==record["size"],"storage")
            freeze(folder/(str(num)+".json"),record)
            totals.update(record)
            check(sample("replay"),"service")
            if not num%5:
                log(folder,"checked",**dict(totals))
            time.sleep(.24)
        refresh()
    check((totals["rows"],totals["notes"],totals["books"])==(150562,2260,58),"totals")
    check(before==meter(c) and not usage(ROOT/"usage.jsonl",offset) and
          inventory(c,old,config["embedding"],c.guard)==original and sample("final"),"unexpected_change")
    log(folder,"complete",**dict(totals),old=len(old),models=0,seconds=round(time.monotonic()-start,2))


if __name__=="__main__":
    safe(lambda:run("shelf-links",exercise))

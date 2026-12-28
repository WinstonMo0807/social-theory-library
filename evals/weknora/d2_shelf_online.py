"""Single-flight import and native readback, with durable checkpoints per edition.

No consumer rights are granted by these receipts. Only the isolated administrative
experiment may use this document list, and only after checking the live STL scope.
"""
from hashlib import sha256
from pathlib import Path
from uuid import UUID,uuid5
import sys
import time

from d2_bound_service import BASE,ROOT,FOLDER,check,read,log,safe,sha,freeze,binding,run,members,desk
from d2_bound_online import get,require_fields,STAGES,rowfields
from d2_shelf_scope import meter,confinement,NAMES
import d2_shelf_packets as sp

PACKETS="ac85fb3c713ca45b4defde88b8fd06923c373f6e4d6273ad20d6a8728c6af1ca"
DONE=FOLDER/"shelf-native-1"


def document(approval):
    return str(uuid5(UUID(approval["binding"]["kb"]),approval["document"]))


def checked():
    check(sha(sp.SEAL)==PACKETS,"receipt")
    plan=read(sp.SEAL)
    check(plan["binding"]==sp.BINDING and plan["scope"]==sp.bp.SHA and
          plan["code"]==[sha(Path(p)) for p in (sp.__file__,sp.bp.__file__,sp.bp.plans.__file__)],"changed_input")
    return plan["documents"]


def inventory(c,approvals,level):
    subset={document(a):a for a in approvals if a["access"]==level}
    kb=next(iter(subset.values()))["binding"]["kb"]
    docs=get(c,"knowledge-bases/"+kb+"/knowledge",page=1,page_size=100)
    data=docs["data"] or []
    check(docs["total"]==len(data)==len({r["id"] for r in data}) and len(data)<=len(subset),"inventory")
    result={}
    for row in data:
        a=subset[row["id"]]
        require_fields(row,dict(type="passage",knowledge_base_id=kb,embedding_model_id=a["binding"]["embedding"]),"identity")
        state=(row["parse_status"],row["enable_status"])
        check(state in (("processing","disabled"),("completed","enabled")),"state")
        result[row["id"]]=state[0]=="completed"
    return result


def check_target(c,config,target,level):
    confinement()
    check(binding(c,config,NAMES[level])==target,"isolation")


def append(c,folder,a,i,packet):
    raw=sp.bp.pack(packet)
    check(sha256(raw).hexdigest()==a["hashes"][i] and packet["Source"]["Access"]==a["access"] and
          packet["Source"]["Document"]==a["document"],"hash")
    c.guard()
    kb=a["binding"]["kb"]
    start=time.monotonic()
    response=c.session.post("knowledge-bases/"+kb+"/knowledge/stl-edition",content=raw,
                            headers={"Content-Type":"application/json"},timeout=90 if packet["Commit"] else 30)
    elapsed=round((time.monotonic()-start)*1000,2)
    c.guard()
    if response.status_code!=200:
        stage=response.json().get("stage") if response.status_code==409 else None
        log(folder,"refused",batch=i,status=response.status_code,reason=stage if stage in STAGES else "unknown")
        raise ValueError("upstream")
    check(response.json()["success"],"response")
    record=response.json()["data"]
    length=len(packet["Entries"])
    require_fields(record,dict(Document=a["document"],Knowledge=document(a),Start=min(32*i,a["count"]),
        Count=length,Verified=a["count"] if packet["Commit"] else length),"service")
    check(not packet["Commit"] or record["Ready"],"disabled")
    return record["Ready"],elapsed


def doc_state(c,a,source,title,ready):
    doc=document(a)
    fields=dict(id=doc,type="passage",title=title,metadata=source,file_hash=source["FileHash"],
        knowledge_base_id=a["binding"]["kb"],embedding_model_id=a["binding"]["embedding"],summary_status="none",
        enable_status="enabled" if ready else "disabled",parse_status="completed" if ready else "processing")
    row=get(c,"knowledge/"+doc)["data"]
    require_fields(row,fields,"document")
    check((row["storage_size"]>0 if ready else row["storage_size"]==0),"storage")
    return row["storage_size"]


def probe(c,a,first,ready):
    c.guard()
    kb=a["binding"]["kb"]
    doc=document(a)
    body=dict(query_text="",query_embedding=first["Vectors"][0],match_count=5,
              knowledge_ids=[doc],disable_keywords_match=True,skip_context_enrichment=True)
    result=c.session.post("knowledge-bases/"+kb+"/hybrid-search",json=body).raise_for_status().json()
    hits=result["data"] or []
    check(result["success"] and isinstance(hits,list) and bool(hits)==ready and len(hits)<=5,"vector_probe")
    check(all(h["knowledge_id"]==doc and h.get("knowledge_base_id")==kb and h["match_type"]==0 and
              h["chunk_metadata"]["Source"]==first["Source"] for h in hits),"cross_scope")
    return {h["id"]:h for h in hits}


def verify_rows(c,a,source,entries,hits,authorize,item):
    doc=document(a)
    seen=set()
    confirmed=set()
    for page in range(1,1+(len(entries)+95)//96):
        if page%4==1:
            authorize(item)
        response=get(c,"chunks/"+doc,page=page,page_size=96)
        check(response["total"]==a["count"]==len(entries) and response["page"]==page and response["data"],"total")
        for row in response["data"]:
            n=row["chunk_index"]
            check(n not in seen and 0<=n<len(entries),"ordinal")
            wanted=rowfields(a["binding"]["kb"],doc,source,entries[n],True)
            require_fields(row,wanted,"readback")
            seen.add(n)
            if row["id"] in hits:
                h=hits[row["id"]]
                require_fields(h,{k:wanted[k] for k in ("chunk_index","chunk_type","content","start_at","end_at",
                                                        "source_locators","knowledge_id","knowledge_base_id")},"hit")
                check(h["chunk_metadata"]==wanted["metadata"],"locator")
                confirmed.add(row["id"])
        time.sleep(.035)
    check(len(seen)==a["count"] and confirmed==set(hits),"incomplete")


def one(c,config,folder,sample,item,a,docs,authorize,store,num,*,read_only):
    started=time.monotonic()
    level=a["access"]
    check_target(c,config,a["binding"],level)
    before=meter(c)
    entries=[]
    durations=[]
    state=None
    checkpoint=c.guard
    for i,packet in enumerate(sp.packets(item,docs,authorize,checkpoint,store)):
        if not i%24:
            check_target(c,config,a["binding"],level)
            check(sample("replay" if read_only else "upload"),"services")
        if not i:
            first=packet
        if packet["Commit"]:
            check(i+1==len(a["hashes"]) and len(entries)==a["count"] and state is not None,"complete")
            if not state:
                doc_state(c,a,first["Source"],item["title"],False)
                probe(c,a,first,False)
                authorize(item)
        if read_only:
            check(sha256(sp.bp.pack(packet)).hexdigest()==a["hashes"][i],"replay_identity")
            state=True
        else:
            checkpoint()
            if level=="registered":
                members(c)
            ready,elapsed=append(c,folder,a,i,packet)
            if not packet["Commit"]:
                check(state is None or state==ready,"unexpected_transition")
                state=ready
                durations.append(elapsed)
            else:
                commit_ms=elapsed
        entries.extend(packet["Entries"])
        if (i+1)%64==0:
            log(folder,"batch",edition=num,verified=len(entries))
        time.sleep(.055 if not read_only else .015)
    check(packet["Commit"],"no_commit")
    check_target(c,config,a["binding"],level)
    source=first["Source"]
    usage=doc_state(c,a,source,item["title"],True)
    after=meter(c)
    check(before["quota"]==after["quota"] and (after["used"]-before["used"]==(0 if state else usage)),"meter")
    authorize(item)
    hits=probe(c,a,first,True)
    verify_rows(c,a,source,entries,hits,authorize,item)
    authorize(item)
    check_target(c,config,a["binding"],level)
    check(sample("checked"),"readback")
    rec=dict(source=PACKETS,document=document(a),number=num,level=level,size=usage,count=len(entries),
             hashes=sha256(sp.bp.pack(a["hashes"])).hexdigest(),read_only=read_only,
             existing=state,commit_ms=None if read_only else commit_ms,ms=durations,hits=len(hits),
             elapsed=round(time.monotonic()-started,3))
    freeze(folder/(str(num)+".json"),rec)
    if not read_only:
        freeze(DONE/(a["document"]+".json"),rec)
    log(folder,"book",edition=num,level=level,rows=len(entries),links=len(hits),seconds=rec["elapsed"],bytes=usage)


def exercise(c,config,folder,sample,limit,read_only):
    from readonly import g
    from theory_jobs import Archive
    from edition_audit import expected_documents,inventory as old_inventory
    from d2_model_probe import usage
    DONE.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(DONE)
    approvals=checked()
    stats=meter(c)
    offset=(ROOT/"usage.jsonl").stat().st_size
    old=expected_documents(c,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    initial=old_inventory(c,old,config["embedding"],c.guard)
    count=0
    with Archive(BASE/"artifacts") as store:
        conf,docs,items,authorize=sp.scope(c.guard,store)
        check(len(approvals)==len(items)==57,"total")
        inventory_start={}
        for level in NAMES:
            check_target(c,config,conf["targets"][level],level)
            inventory_start.update(inventory(c,approvals,level))
        for num,(a,item) in enumerate(zip(approvals,items,strict=True),1):
            if num>limit:
                break
            authorize(item)
            level=item["access"]
            check(a["binding"]==conf["targets"][level] and level==a["access"] and
                  a["document"]==docs["books"][item["edition"]]["document"] and item["kw"]==a["count"],"cross_binding")
            done=DONE/(a["document"]+".json")
            if done.exists():
                receipt=read(done)
                check(not done.is_symlink() and inventory_start[document(a)] and receipt["source"]==PACKETS and
                      receipt["document"]==document(a) and receipt["count"]==a["count"] and
                      receipt["level"]==level and not receipt["read_only"],"changed_checkpoint")
                if not read_only:
                    continue
            check(not read_only or done.exists(),"unverified_document")
            one(c,config,folder,sample,item,a,docs,authorize,store,num,read_only=read_only)
            count+=1
            time.sleep(.65)
        authorize(items[0])
    for level in NAMES:
        current=inventory(c,approvals,level)
        check(all(current.get(document(a)) for a in approvals[:limit] if a["access"]==level),"not_ready")
    after=meter(c)
    check(old_inventory(c,old,config["embedding"],c.guard)==initial and not usage(ROOT/"usage.jsonl",offset)
          and sample("final"),"unexpected_change")
    log(folder,"finished",processed=count,through=limit,read_only=read_only,old=len(old),
        delta=after["used"]-stats["used"],models=0)


def main():
    read_only=sys.argv[1]=="verify"
    limit=int(sys.argv[2])
    check(sys.argv[1] in ("import","verify") and 1<=limit<=57,"mode")
    program,pin=(None,None) if read_only else (Path(sys.argv[3]),sys.argv[4])
    run("shelf-"+sys.argv[1],lambda *args:exercise(*args,limit,read_only),program,pin)


if __name__=="__main__":
    safe(main)

"""Pass each sealed public batch through the service. No content or credentials in receipts."""
from hashlib import sha256
from pathlib import Path
import sys
import time
from uuid import UUID,uuid5

from d2_bound_service import BASE,ROOT,FOLDER,NAME,binding,run,read,log,check,safe,sha
import d2_bound_packets as bp

PIN="348e17ad98d23bad2e72df0b2d4bee4e40d78de67dc726eb9efea04382c59d72"
STAGES=set("configuration binding busy caller kb sharing engine model namespace replay create document state incomplete total changed activation window insert partial readback points unverified tenant document_lock quota lock enable_rows enable_document meter rejected".split())


def require_fields(record,expected,kind):
    for key,value in expected.items():
        if key not in record or record[key]!=value:
            print("mismatch",kind,key,"missing" if key not in record else "value",flush=True)
            raise ValueError(kind)


from catalog.services.retrieval.edition_live import EditionScope,rowkey,rowfields


def get(c,path,**params):
    c.guard()
    response=c.session.get(path,params=params).raise_for_status().json()
    check(response["success"],"api")
    return response


def audit(c,folder,kb,doc,header,rows,ready):
    docs=get(c,"knowledge-bases/"+kb+"/knowledge",page=1,page_size=2)
    check(docs["total"]==len(docs["data"])==1 and docs["data"][0]["id"]==doc,"inventory")
    info=get(c,"knowledge/"+doc)["data"]
    require_fields(info,dict(id=doc,knowledge_base_id=kb,type="passage",title=header["Title"],
        embedding_model_id=read(FOLDER/"binding.json")["embedding"],file_hash=header["Source"]["FileHash"],
        metadata=header["Source"],parse_status="completed" if ready else "processing",
        enable_status="enabled" if ready else "disabled",summary_status="none"),"knowledge")
    check((info["storage_size"]>0 if ready else info["storage_size"]==0),"storage")
    seen=set()
    for page in range(1,1+(len(rows)+31)//32):
        reply=get(c,"chunks/"+doc,page=page,page_size=32)
        check(reply["total"]==len(rows) and reply["page"]==page and reply["data"],"chunk_count")
        for row in reply["data"]:
            n=row["chunk_index"]
            check(n not in seen and 0<=n<len(rows),"ordinal")
            require_fields(row,rowfields(kb,doc,header["Source"],rows[n],ready),"row")
            seen.add(n)
        time.sleep(.12)
    check(len(seen)==len(rows),"missing")
    log(folder,"native_read",documents=1,rows=len(seen),ready=ready,accounted=info["storage_size"])
    return info["storage_size"]


def send(c,folder,kb,doc,i,packet,approval):
    raw=bp.pack(packet)
    check(sha256(raw).hexdigest()==approval["hashes"][i],"seal")
    c.guard()
    start=time.monotonic()
    res=c.session.post("knowledge-bases/"+kb+"/knowledge/stl-edition",content=raw,
                       headers={"Content-Type":"application/json"})
    duration=round(1000*(time.monotonic()-start),1)
    if res.status_code!=200:
        stage=res.json().get("stage") if res.status_code==409 else None
        log(folder,"refused",packet=i,status=res.status_code,reason=stage if stage in STAGES else "unknown")
        raise ValueError("service")
    body=res.json()
    check(body["success"],"request")
    expected=len(packet["Entries"])
    receipt=body["data"]
    require_fields(receipt,dict(Document=approval["document"],Knowledge=doc,Start=min(32*i,approval["count"]),
                   Count=expected,Verified=approval["count"] if packet["Commit"] else expected),"receipt")
    check(not packet["Commit"] or receipt["Ready"],"commit")
    log(folder,"verified",packet=i,count=receipt["Verified"],enabled=receipt["Ready"],ms=duration)
    c.guard()
    return receipt["Ready"]


def probe(c,folder,kb,doc,first,rows,ready):
    # Self-vector test only. This measures scope and identity, not scholarly relevance.
    c.guard()
    index={rowkey(doc,e["Position"]["Window"]):e for e in rows}
    query=first["Entries"][0]["Fragments"][0][:36].strip()
    request=dict(query_text=query,knowledge_ids=[doc],match_count=20,query_embedding=first["Vectors"][0])
    reply=c.session.post("knowledge-bases/"+kb+"/hybrid-search",json=request).raise_for_status().json()
    hits=reply["data"] or []
    log(folder,"native_pool",success=reply["success"] is True,results=len(hits),requested=20,
        within_scope=sum(h.get("id") in index and h.get("knowledge_id")==doc for h in hits),
        unique=len({h.get("id") for h in hits}),ready=ready)
    check(reply["success"] and isinstance(hits,list) and bool(hits)==ready,"recall")
    for hit in hits:
        e=index[hit["id"]]
        p=e["Position"]
        require_fields(hit,dict(knowledge_id=doc,content=e["Fragments"][0],start_at=p["Offset"],
                                end_at=p["Offset"]+len(e["Fragments"][0])),"hit")
    log(folder,"hybrid",hits=len(hits),ready=ready)


def recall(c,folder,kb,first,rows,item,current,plan):
    from readonly import g
    src=first["Source"]
    key=item["edition"]
    books={key:(src,rows)}
    scope=EditionScope(kb,books,[key],["public"])
    def fresh():
        c.guard()
        current()
        check(bp.plans.snapshot(g,item)==plan["info"] and item["access"]=="public","current")
        return {key:src}
    def send_query(method,path,**kw):
        c.guard()
        r=c.session.request(method,path,**kw).raise_for_status().json()
        hits=r["data"] or []
        from collections import Counter
        log(folder,"returned",count=len(hits),types=dict(Counter(h["match_type"] for h in hits)))
        return r
    for mode in ("hybrid","keyword","vector"):
        c.guard()
        started=time.monotonic()
        result=scope.retrieve(send_query,first["Entries"][0]["Fragments"][0][:36].strip(),fresh,
                   mode=mode,vector=first["Vectors"][0])
        verified=scope.catalog(result,g,["public"],{},fresh,{key:item["scope"]})
        log(folder,"current_evidence",mode=mode,matched=len(verified["matches"]),context=len(verified["reading"]),
            ms=round((time.monotonic()-started)*1000,1))
        check(verified["matches"],"missing")
        time.sleep(.4)


def trial(mode,c,config,folder,sample):
    from readonly import g
    from theory_jobs import Archive
    from edition_audit import expected_documents,inventory
    from d2_model_probe import usage
    offset=(ROOT/"usage.jsonl").stat().st_size
    approved=FOLDER/"public-packets.json"
    check(sha(approved)==PIN and sha(FOLDER/"binding.json")==bp.BINDING,"approval")
    seal=read(approved)
    target=binding(c,config,NAME)
    check(seal["binding"]==target and sha(Path(bp.__file__))==seal["code"] and seal["manifest"]==bp.MANIFEST,"pins")
    kb=target["kb"]
    doc=str(uuid5(UUID(kb),seal["document"]))
    old=expected_documents(c,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    before=inventory(c,old,config["embedding"],c.guard)
    log(folder,"original_inventory",documents=len(old))
    with Archive(BASE/"artifacts") as store:
        docs,items,statuses,current=bp.inputs(c.guard,store)
        item=bp.selected(items)
        plan,book=bp.load(item,docs,statuses,c.guard,store)
        rows=[]
        stamp=None
        for i,packet in enumerate(bp.packets(item,plan,book,statuses,current,c.guard)):
            if i==0:
                first=packet
            if i%4==0:
                check(sample("batch") and binding(c,config,NAME)==target,"pre_batch")
            rows.extend(packet["Entries"])
            if mode=="stock":
                check(sha256(bp.pack(packet)).hexdigest()==seal["hashes"][i],"resumed_input")
            else:
                if packet["Commit"] and not enabled:
                    audit(c,folder,kb,doc,first,rows,False)
                    probe(c,folder,kb,doc,first,rows,False)
                    current()
                enabled=send(c,folder,kb,doc,i,packet,seal)
                if mode=="pause":
                    check(not enabled,"already_ready")
                    audit(c,folder,kb,doc,first,rows,False)
                    probe(c,folder,kb,doc,first,rows,False)
                    break
                if packet["Commit"]:
                    stamp=audit(c,folder,kb,doc,first,rows,True)
                    current()
                    check(send(c,folder,kb,doc,i,packet,seal) and send(c,folder,kb,doc,0,first,seal),"repeat")
            time.sleep(.3)
        current()
        if mode!="pause":
            check(len(rows)==seal["count"] and i+1==len(seal["hashes"]) and packet["Commit"],"complete")
            total=audit(c,folder,kb,doc,first,rows,True)
            check(stamp is None or total==stamp,"double_meter")
            recall(c,folder,kb,first,rows,item,current,plan)
        current()
    check(binding(c,config,NAME)==target and inventory(c,old,config["embedding"],c.guard)==before and
          sample("post"),"final")
    calls=usage(ROOT/"usage.jsonl",offset)
    log(folder,"finished",model=calls,unchanged=len(old),mode=mode)
    check(not calls,"model_used")


def main():
    mode=sys.argv[1]
    check(mode in ("pause","resume","stock"),"mode")
    program,pin=(None,None) if mode=="stock" else (Path(sys.argv[2]),sys.argv[3])
    run(mode,lambda *args:trial(mode,*args),program,pin)


if __name__=="__main__":
    safe(main)

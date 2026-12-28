"""Single-request retrieval across individually authorized edition projections.

Private experiment only. The caller loads an authenticated principal, a local
approval set and a session fixed to the dedicated Standard instance. No input
from the question can add KBs, editions, filters, URLs or model identities.
"""
from math import isfinite
from uuid import UUID,uuid5

from .academic_exact import live_scope
from .edition_live import need,rowkey


def plan(user,selected,shelf):
    need(isinstance(selected,(list,tuple)) and 0<len(selected)<=58 and len(set(selected))==len(selected)
         and set(selected)<=shelf.keys())
    actor,statuses,current=live_scope(user,list(selected))
    need({v["edition"] for v in current}==set(selected))
    bindings={}
    for item in current:
        entry=shelf[item["edition"]]
        info=entry["info"]
        source=info["source"]
        need(item==source and item["access"] in statuses and (item["access"]=="public" or
             (actor and item["access"]=="registered")) and entry["access"]==item["access"])
        kb=entry["kb"]
        need(str(UUID(kb))==kb and info["expected"]>0 and entry["complete"] is True)
        doc=str(uuid5(UUID(kb),info["document"]))
        need(doc not in bindings)
        bindings[doc]=entry
    need(len({b["info"]["model"] for b in bindings.values()})==1 and
         len({b["info"]["generation"] for b in bindings.values()})==1)
    return actor,statuses,bindings


def request_body(bindings,query,mode,limit,vector):
    need(bindings and type(limit) is int and 0<limit<=120 and mode in ("vector","keyword","hybrid")
         and isinstance(query,str) and (mode=="vector" or query.strip()))
    kbs=sorted({b["kb"] for b in bindings.values()})
    payload=dict(query_text=query,match_count=limit,knowledge_base_ids=kbs,knowledge_ids=sorted(bindings),
        disable_keywords_match=mode=="vector",disable_vector_match=mode=="keyword",
        skip_context_enrichment=True)
    if mode!="keyword":
        need(vector is not None and len(vector)==384 and all(type(v) in (float,int) and isfinite(v) for v in vector))
        payload["query_embedding"]=vector
    return "knowledge-bases/"+kbs[0]+"/hybrid-search",payload


def check_candidate(hit,entry):
    """Require exact edition, publication, anchor and raw evidence before hydrating the citation."""
    info=entry["info"]
    s=info["source"]
    metadata=hit["chunk_metadata"]
    src=metadata["Source"]
    p=metadata["Evidence"]
    expected=dict(Document=info["document"],Work=s["work"],Edition=s["edition"],Asset=s["asset"],
        Revision=s["rev"],Publication=s["revision"],Access=s["access"],TextHash=info["text_hash"],
        FileHash=entry["file_hash"],Model=info["model"],Count=info["expected"])
    doc=str(uuid5(UUID(entry["kb"]),info["document"]))
    need(src==expected and hit["knowledge_id"]==doc and hit["knowledge_base_id"]==entry["kb"]
         and hit["chunk_type"]=="text" and hit["id"]==rowkey(doc,p["Window"]) and
         type(hit["match_type"]) is int and hit["match_type"] in (0,1) and
         type(hit["score"]) in (int,float) and isfinite(hit["score"]) and
         all(type(n) is int for n in (p["Ordinal"],hit["chunk_index"],hit["start_at"],hit["end_at"],p["Offset"]))
         and hit["chunk_index"]==p["Ordinal"] and 0<=p["Ordinal"]<src["Count"] and
         hit["start_at"]==p["Offset"] and hit["end_at"]==p["Offset"]+len(hit["content"]) and
         len(p["Segments"])==1)
    seg=p["Segments"][0]
    need(all(type(n) is int for n in (seg["Page"],seg["Start"],seg["End"]))
         and seg["Page"]>0 and 0<=seg["Start"]<seg["End"] and p["Offset"]>=seg["Start"]
         and seg["Checksum"]==p["Checksum"] and seg["End"]-seg["Start"]==len(hit["content"]) and
         hit["source_locators"]==[dict(type="pdf",mapping="exact",source_id=p["Anchor"],
         source_hash=src["FileHash"],page=seg["Page"],quote=hit["content"])])
    return dict(id=p["Window"],source_revision=s["revision"])


def verify_projection(hits,ids,generation):
    """Cross-check remote page identities as well as the canonical quote/anchor check below."""
    from catalog.discovery_index_models import DiscoveryDocument
    from catalog.models import RevisionPage
    pages = [h["chunk_metadata"]["Evidence"]["Segments"][0]["PageID"] for h in hits]
    need(all(str(UUID(value))==value for value in pages))
    snapshots = {str(key):(str(rev),n,label,checksum) for key,rev,n,label,checksum in
        RevisionPage.objects.filter(pk__in=pages).values_list(
            "pk","document_revision_id","page_number","printed_label","content_hash")}
    fingerprints = {str(key):stamp for key,stamp in DiscoveryDocument.objects.filter(
        generation=generation,pk__in=ids,channel="passages",keyword_ready=True,
        vector_ready=True).values_list("pk","input_hash")}
    for identifier,page,hit in zip(ids,pages,hits,strict=True):
        meta = hit["chunk_metadata"]
        proof = meta["Evidence"]
        segment = proof["Segments"][0]
        need(fingerprints.get(identifier)==proof["InputHash"] and
             snapshots.get(page)==(meta["Source"]["Revision"],segment["Page"],
                                   segment["Label"],segment["PageHash"]))


def search(request,user,selected,shelf,generation,query,authorize,*,mode="hybrid",limit=20,vector=None,
           references_only=False):
    """Return native STL rows in engine order. No second vector, fusion, rank or expansion here."""
    from .weknora import active_generation,approved,validate_discovery_results
    from ..knowledge_sources import digest
    def current():
        authorize()
        check=plan(user,selected,shelf)
        active = active_generation()
        if references_only:
            need(active is not None and generation==active and generation.uid==active.uid
                 and generation.status==active.status=="active"
                 and generation.dimensions==active.dimensions==384
                 and generation.config_snapshot==active.config_snapshot)
        need(generation==active and all(
            b["info"]["generation"]==str(generation.pk) and
            b["info"]["model"]==generation.config_snapshot["embedding_artifact"]
            for b in check[2].values()))
        return check
    identity=current()
    _,statuses,bindings=identity
    path,payload=request_body(bindings,query,mode,limit,vector)
    reply=request("POST",path,json=payload)
    need(current()==identity and reply["success"] is True)
    hits=reply["data"] if reply["data"] is not None else []
    need(isinstance(hits,list) and len(hits)<=limit)
    refs=[]
    scopes=set()
    for hit in hits:
        doc=hit["knowledge_id"]
        need(doc in bindings)
        b=bindings[doc]
        refs.append(check_candidate(hit,b))
        scopes.add(b["info"]["source"]["scope"])
    ids=[r["id"] for r in refs]
    need(len(ids)==len(set(ids)) and all(str(UUID(value))==value for value in ids))
    if not ids:
        return []
    originals=approved(generation,sorted(scopes),statuses,{},sample=ids)
    need(set(ids)==set(originals))
    verify_projection(hits,ids,generation)
    for k,hit in zip(ids,hits,strict=True):
        src,text=originals[k]
        meta=hit["chunk_metadata"]
        s=meta["Source"]
        p=meta["Evidence"]
        seg=p["Segments"][0]
        need(src.scope==bindings[hit["knowledge_id"]]["info"]["source"]["scope"] and src.access==s["Access"]
             and (src.work,src.edition,src.asset,src.revision)==(s["Work"],s["Edition"],s["Asset"],s["Revision"])
             and src.file_sha256==s["FileHash"] and src.revision_checksum==s["TextHash"]
             and src.source_revision==s["Publication"] and src.anchor==p["Anchor"]
             and hit["content"]==text and digest(text)==p["Checksum"]
             and len(src.segments)==1 and (seg["Page"],seg["Start"],seg["End"])==
             tuple(src.segments[0][f] for f in ("page_number","start","end")))
    # The shared STL pipeline immediately hydrates these identifiers under the exact selection.
    # Its untrusted transport must never supply result text or model context.
    if references_only:
        need(current()==identity)
        return [dict(ref,anchor_id=hit["chunk_metadata"]["Evidence"]["Anchor"])
                for ref,hit in zip(refs,hits,strict=True)]
    rows={str(r["id"]):r for r in validate_discovery_results("passages",refs,statuses,filters={})}
    need(set(rows)==set(ids) and all(rows[k]["text"]==originals[k][1] for k in ids))
    need(current()==identity)
    return [rows[k] for k in ids]

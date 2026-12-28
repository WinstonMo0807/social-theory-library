"""Candidate path for page-bound Standard editions. No change to the production provider.

Only trusted local projections may supply the binding and the current-source
callback. Neither raw Wiki text nor a search hit is a source of authority.
"""
from hashlib import sha256
from math import isfinite
from uuid import UUID, uuid5


def need(ok):
    if not ok:
        raise ValueError("invalid edition result or unavailable scope")


def rowkey(doc,window):
    return str(uuid5(UUID(doc),"window/"+window)) if window else ""


def rowfields(kb,doc,src,e,ready):
    p=e["Position"]
    body="\n".join(e["Fragments"])
    locators=[dict(type="pdf",mapping="exact",source_id=p["Anchor"],source_hash=src["FileHash"],
                   page=s["Page"],quote=f) for s,f in zip(p["Segments"],e["Fragments"],strict=True)]
    return dict(id=rowkey(doc,p["Window"]),knowledge_id=doc,knowledge_base_id=kb,chunk_type="text",
                content=body,content_hash=p["Checksum"],chunk_index=p["Ordinal"],content_revision=0,
                is_enabled=ready,index_status="ready" if ready else "processing",
                start_at=p["Offset"],end_at=p["Offset"]+len(body),source_locators=locators,
                pre_chunk_id=rowkey(doc,e["Previous"]),next_chunk_id=rowkey(doc,e["Next"]),
                metadata=dict(Source=src,Evidence=p))


class EditionScope:
    """Bind full, public, preverified editions before sending any query."""

    def __init__(self,kb,books,requested,access):
        need(str(UUID(kb))==kb and books and set(requested)==set(books)
             and len(requested)==len(books) and 0<len(books)<=58 and "public" in access)
        self.kb=kb
        self.documents=[]
        self.by_id={}
        self.sources={}
        for edition,(src,entries) in books.items():
            need(src["Edition"]==edition and src["Access"]=="public" and src["Count"]==len(entries)>0)
            doc=str(uuid5(UUID(kb),src["Document"]))
            need(doc not in self.documents)
            self.documents.append(doc)
            self.sources[edition]=dict(src)
            keys=[e["Position"]["Window"] for e in entries]
            for i,e in enumerate(entries):
                p=e["Position"]
                need(p["Ordinal"]==i and p["Anchor"] and p["Window"] and p["Segments"]
                     and e["Previous"]==(keys[i-1] if i else "")
                     and e["Next"]==(keys[i+1] if i+1<len(keys) else ""))
                row=rowfields(kb,doc,src,e,True)
                need(row["id"] not in self.by_id and sha256(row["content"].encode()).hexdigest()==p["Checksum"])
                for seg,f in zip(p["Segments"],e["Fragments"],strict=True):
                    need(seg["Page"]>0 and 0<=seg["Start"]<seg["End"] and seg["End"]-seg["Start"]==len(f)
                         and sha256(f.encode()).hexdigest()==seg["Checksum"])
                self.by_id[row["id"]]=row

    def separate(self,hits,limit):
        """Upstream v0.9.1 emits scored hits, then adjacent chunks in map iteration order."""
        need(type(limit) is int and 0<limit<=120 and isinstance(hits,list) and len(hits)<=3*limit)
        primary=[]
        context={}
        seen=set()
        for hit in hits:
            key=hit["id"]
            row=self.by_id.get(key)
            need(row and key not in seen)
            seen.add(key)
            need(all(hit[field]==row[field] for field in ("knowledge_base_id","knowledge_id","chunk_type",
                 "content","chunk_index","start_at","end_at","source_locators"))
                 and hit["chunk_metadata"]==row["metadata"])
            kind=hit["match_type"]
            need(type(kind) is int and type(hit["score"]) in (float,int) and isfinite(hit["score"]))
            if kind==2:
                need(hit["score"]==0)
                context[key]=row
            else:
                need(kind in (0,1) and len(primary)<limit)
                primary.append(row)
        # Only immediate neighbours of an actual matched passage count as
        # reading context. The same neighbour can support several matches.
        adjacent={}
        for row in primary:
            for key in (row["pre_chunk_id"],row["next_chunk_id"]):
                if key and key in context:
                    adjacent.setdefault(key,[]).append(row["id"])
        need(adjacent.keys()==context.keys())
        return primary,[(context[k],parents) for k,parents in adjacent.items()]

    def retrieve(self,request,query,current,*,limit=20,mode="hybrid",vector=None):
        need(type(limit) is int and 0<limit<=120 and mode in ("keyword","vector","hybrid") and query.strip())
        payload=dict(query_text=query,knowledge_ids=list(self.documents),match_count=limit,
                     disable_keywords_match=mode=="vector",disable_vector_match=mode=="keyword")
        if mode!="keyword":
            need(vector is not None and len(vector)==384 and all(isfinite(v) for v in vector))
            payload["query_embedding"]=vector
        need(current()==self.sources)
        reply=request("POST","knowledge-bases/"+self.kb+"/hybrid-search",json=payload)
        need(reply["success"] is True and current()==self.sources)
        return self.separate(reply["data"] if reply["data"] is not None else [],limit)

    def catalog(self,results,generation,access,filters,current,scopes):
        """Re-resolve primary and adjacent evidence with the native STL guards."""
        from .weknora import approved,validate_discovery_results
        primary,context=results
        all_rows=primary+[r for r,_ in context]
        ids={r["id"]:r["metadata"]["Evidence"]["Window"] for r in all_rows}
        need(len(ids)==len(set(ids.values()))==len(all_rows) and current()==self.sources
             and set(scopes)==set(self.sources) and "public" in access)
        refs=[dict(id=ids[r["id"]],source_revision=r["metadata"]["Source"]["Publication"]) for r in all_rows]
        rows={str(row["id"]):row for row in validate_discovery_results("passages",refs,access,filters=filters)}
        need(set(ids.values())==set(rows))
        for start in range(0,len(refs),100):
            keys=[r["id"] for r in refs[start:start+100]]
            tokens={scopes[r["metadata"]["Source"]["Edition"]] for r in all_rows[start:start+100]}
            originals=approved(generation,list(tokens),access,filters,sample=keys)
            for r in all_rows[start:start+100]:
                k=ids[r["id"]]
                source,body=originals[k]
                src=r["metadata"]["Source"]
                evidence=r["metadata"]["Evidence"]
                need(source.anchor==evidence["Anchor"] and source.edition==src["Edition"] and
                     source.revision==src["Revision"] and source.asset==src["Asset"] and source.work==src["Work"]
                     and source.file_sha256==src["FileHash"] and source.access==src["Access"]
                     and source.source_revision==src["Publication"] and body==rows[k]["text"]==r["content"])
                for a,b in zip(source.segments,evidence["Segments"],strict=True):
                    need((a["page_number"],a["start"],a["end"])==(b["Page"],b["Start"],b["End"]))
        need(current()==self.sources)
        return {"matches":[rows[ids[r["id"]]] for r in primary],
                "reading":[(rows[ids[r["id"]]],[ids[k] for k in parents]) for r,parents in context]}

"""A local pilot approval set containing digests only. Rebuild the packets from current primary sources."""
from hashlib import sha256
import json
from pathlib import Path

from d2_bound_service import ROOT,LIVE,FOLDER,NAME,read
from d2_discourse_plan import guarded
from d2_edition_codec import MANIFEST,plans
from d2_unseen import SHA,freeze,sha,shelf,valid
from d2_prefix import safe

BINDING="cd148f09164a4415354dfd908d037d531dde53affbeca8436b33b6eb1ef53f8f"
WIDTH=32


def pack(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def selected(items):
    sample=read(ROOT/"phase3-20261224/receipt.json")
    values=sample["bindings"].values()
    editions={v["source"]["edition"] for v in values}
    valid(len(values)==628 and len(editions)==1,"known public edition")
    first,=[v for v in items if v["edition"] in editions and v["access"]=="public" and v["kw"]==628]
    return first


def inputs(check,store):
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval import edition_bundle as eb
    from catalog.services import discovery_projection as dp
    from readonly import g
    docs=store.get(MANIFEST)
    valid(digest(docs)==MANIFEST and docs["scope"]==SHA and
          docs["code"]==[sha(Path(p)) for p in (plans.__file__,eb.__file__)],"frozen documents")
    items,statuses,live=shelf(check)
    index=dp.verify_generation_index(g)
    valid(index["updatedAt"]==read(LIVE/"index.json")["updated"] and g.dimensions==384,"index")
    def current():
        live()
        valid(dp.verify_generation_index(g)==index,"index changed")
    return docs,items,statuses,current


def load(item,docs,statuses,check,store):
    from readonly import g
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval.compiled_evidence import identity
    pointer=docs["books"][item["edition"]]
    plan=store.get(pointer["key"])
    valid(identity(plan)==pointer["body"] and plans.snapshot(g,item)==plan["info"] and
          item["access"]=="public" and plan["source_complete"],"unapproved")
    book=authorized_volume(item,statuses,check,raw_only=True)
    info=plan["info"]
    s=info["source"]
    valid(all(s[k]==book.source[k] for k in s) and info["text_hash"]==book.source["text_hash"],"wrong source")
    return plan,book


def vectors(g,item,part):
    from research_tasks import documents
    from catalog.services import discovery_projection as dp
    from catalog.services.discovery_indexing import _valid_cached_vector
    fields=["id","channel","access_status","source_type","source_id","source_revision","scope_token",
            "input_hash","normalized_text"]
    keys=[r[0] for r in part]
    db={str(r["id"]):r for r in documents(g,item).filter(vector_ready=True,pk__in=keys).values(*fields)}
    raw=dp.meili("POST",f"/indexes/{g.uid}/documents/fetch",dict(ids=keys,limit=len(keys),retrieveVectors=True,
                                                              fields=fields+["_vectors"]))["results"]
    found={r["id"]:r for r in raw}
    valid(len(keys)==len(raw)==len(found) and set(keys)==found.keys()==db.keys(),"missing vectors")
    result=[]
    for k in keys:
        valid(all(found[k][f]==str(db[k][f]) for f in fields),"changed vector input")
        v=_valid_cached_vector(found[k]["_vectors"]["discovery"],384)
        valid(v is not None,"invalid vector")
        result.append(v)
    return result


def packets(item,plan,book,statuses,current,check):
    from readonly import g
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval.edition_bundle import read_batch
    info=plan["info"]
    src=info["source"]
    header=dict(Document=info["document"],Work=src["work"],Edition=src["edition"],Asset=src["asset"],
                Revision=src["rev"],Publication=src["revision"],Access=src["access"],TextHash=info["text_hash"],
                FileHash=book.source["asset_hash"],Model=info["model"],Count=info["expected"])
    def fresh():
        check()
        return plans.snapshot(g,item)
    def allowed(source):
        return source["access"]=="public" and source["access"] in statuses and all(item[k]==v for k,v in source.items())
    def verify(rows):
        return plans.rows(g,item,book,info,check,rows)
    ids=[r[0] for group in plan["groups"] for r in group["rows"]]
    valid(len(ids)==len(set(ids))==header["Count"],"incomplete")
    offsets=[]
    total=0
    for page in book.pages:
        offsets.append(total)
        total+=len(page.text)+1
    i=0
    for j in range(len(plan["groups"])):
        current()
        _,batch=read_batch(plan,fresh,allowed,j,verify,check)
        for pos in range(0,len(batch),WIDTH):
            part=batch[pos:pos+WIDTH]
            entries=[]
            current()
            for window,n,a,b,anchor,checksum,model_input in part:
                page=book.pages[n-1]
                body=page.text[a:b]
                valid(digest(body)==checksum and ids[i]==window,"moved window")
                p=dict(Window=window,Anchor=anchor,Checksum=checksum,InputHash=model_input,Ordinal=i,
                       Offset=offsets[n-1]+a,Segments=[dict(Page=n,Label=page.label,PageID=page.key,
                       PageHash=page.checksum,Start=a,End=b,Checksum=checksum)])
                entries.append(dict(Position=p,Fragments=[body],Previous=ids[i-1] if i else "",
                                    Next=ids[i+1] if i+1<len(ids) else ""))
                i+=1
            send=dict(Source=header,Title=item["title"],Entries=entries,Vectors=vectors(g,item,part),Commit=False)
            current()
            valid(fresh()==info,"updated job")
            yield send
    current()
    valid(i==header["Count"],"lost input")
    yield dict(Source=header,Title=item["title"],Entries=[],Vectors=[],Commit=True)


def seal(check,store):
    valid(sha(FOLDER/"binding.json")==BINDING,"bound KB")
    meta=read(FOLDER/"binding.json")
    docs,items,statuses,current=inputs(check,store)
    item=selected(items)
    plan,book=load(item,docs,statuses,check,store)
    stamps=[]
    sizes=[]
    for packet in packets(item,plan,book,statuses,current,check):
        raw=pack(packet)
        stamps.append(sha256(raw).hexdigest())
        sizes.append(len(raw))
    current()
    valid(meta["name"]==NAME and len(stamps)==21 and max(sizes)<512*1024,"sizes")
    payload=dict(binding=meta,document=plan["info"]["document"],count=item["kw"],hashes=stamps,
                 code=sha(Path(__file__)),manifest=MANIFEST)
    print("sealed",freeze(FOLDER/"public-packets.json",payload),len(stamps),sum(sizes),max(sizes))


if __name__=="__main__":
    safe(lambda:guarded("edition-packets",seal))

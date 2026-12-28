"""Preflight exact batches under the existing local test admin. No writes to the service."""
from hashlib import sha256
from pathlib import Path
import time

from d2_bound_service import FOLDER,read,check,safe,sha,freeze
from d2_discourse_plan import guarded
from d2_shelf_scope import FILE,NAMES,confinement
import d2_bound_packets as bp

BINDING="e85732dc3943301154403c81c8e64cb2b08378f1b7054fa4d806d6de187fd0b0"
SEAL=FOLDER/"shelf-requests.json"


def scope(checkpoint,store):
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval.academic_exact import live_scope
    import context_desk as desk
    confinement()
    check(sha(FILE)==BINDING,"scope")
    conf=read(FILE)
    check(conf["scope"]==bp.SHA and set(conf["targets"])==set(NAMES),"wrong_config")
    docs,items,statuses,refresh=bp.inputs(checkpoint,store)
    pilot=bp.selected(items)
    user=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    desk.access(user)
    def current():
        checkpoint()
        refresh()
    def authorize(item):
        current()
        user.refresh_from_db(fields=["is_active"])
        check(user.is_active and item["access"] in NAMES and item!=pilot,"withdrawn")
        who,access,visible=live_scope(user,[item["edition"]])
        check(who and len(visible)==1 and all(item[k]==v for k,v in visible[0].items()) and
              item["access"] in access and item["access"] in statuses,"unavailable")
    part=sorted((i for i in items if i!=pilot),key=lambda x:(x["access"],x["kw"],x["edition"]))
    check(len(part)==57 and sum(i["kw"] for i in part)==149934,"catalog")
    return conf,docs,part,authorize


def packets(item,docs,authorize,checkpoint,store):
    from readonly import g
    from catalog.services.academic_reading import digest,authorized_volume
    from catalog.services.retrieval.compiled_evidence import identity
    from catalog.services.retrieval.edition_bundle import read_batch
    authorize(item)
    pointer=docs["books"][item["edition"]]
    plan=store.get(pointer["key"])
    check(identity(plan)==pointer["body"] and bp.plans.snapshot(g,item)==plan["info"] and
          plan["source_complete"],"frozen_book")
    book=authorized_volume(item,[item["access"]],checkpoint,raw_only=True)
    info=plan["info"]
    s=info["source"]
    check(all(book.source[k]==v for k,v in s.items()) and info["text_hash"]==book.source["text_hash"],"edition")
    source=dict(Document=info["document"],Work=s["work"],Edition=s["edition"],Asset=s["asset"],
        Revision=s["rev"],Publication=s["revision"],Access=s["access"],TextHash=info["text_hash"],
        FileHash=book.source["asset_hash"],Model=info["model"],Count=info["expected"])
    prefix=dict(Source=source,Title=item["title"])
    def fresh():
        checkpoint()
        return bp.plans.snapshot(g,item)
    def allowed(src):
        return src["access"] in NAMES and all(item[k]==v for k,v in src.items())
    def verify(rows):
        return bp.plans.rows(g,item,book,info,checkpoint,rows)
    keys=[r[0] for group in plan["groups"] for r in group["rows"]]
    check(len(keys)==len(set(keys))==source["Count"]==item["kw"],"size")
    offsets=[]
    total=0
    for page in book.pages:
        offsets.append(total)
        total+=len(page.text)+1
    i=0
    for j in range(len(plan["groups"])):
        authorize(item)
        _,group=read_batch(plan,fresh,allowed,j,verify,checkpoint)
        vs=bp.vectors(g,item,group)
        checkpoint()
        for pos in range(0,len(group),bp.WIDTH):
            entries=[]
            for k,n,a,b,anchor,checksum,model_input in group[pos:pos+bp.WIDTH]:
                page=book.pages[n-1]
                body=page.text[a:b]
                check(digest(body)==checksum and keys[i]==k,"moved")
                p=dict(Window=k,Anchor=anchor,Checksum=checksum,InputHash=model_input,Ordinal=i,
                       Offset=offsets[n-1]+a,Segments=[dict(Page=n,Label=page.label,PageID=page.key,
                       PageHash=page.checksum,Start=a,End=b,Checksum=checksum)])
                entries.append(dict(Position=p,Fragments=[body],Previous=keys[i-1] if i else "",
                                    Next=keys[i+1] if i+1<len(keys) else ""))
                i+=1
            check(fresh()==info,"change")
            yield dict(prefix,Commit=False,Entries=entries,Vectors=vs[pos:pos+bp.WIDTH])
    authorize(item)
    check(i==source["Count"] and fresh()==info,"incomplete")
    yield dict(prefix,Commit=True,Entries=[],Vectors=[])


def approve(item,docs,authorize,checkpoint,store):
    hashes=[]
    size=largest=cost=0
    for packet in packets(item,docs,authorize,checkpoint,store):
        raw=bp.pack(packet)
        check(0<len(raw)<512*1024,"body_limit")
        hashes.append(sha256(raw).hexdigest())
        size+=len(raw)
        largest=max(largest,len(raw))
        cost+=sum(len(e["Fragments"][0].encode())+36*4+8+384*4+16*2*8+24 for e in packet["Entries"])
        checkpoint()
    check(len(hashes)==(item["kw"]+31)//32+1 and packet["Commit"],"unexpected_count")
    return dict(document=packet["Source"]["Document"],access=item["access"],count=item["kw"],
                size=size,largest=largest,cost=cost,hashes=hashes)


def seal(checkpoint,store):
    from catalog.services.academic_reading import digest
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    start=time.monotonic()
    check(inactive() and not resident(checkpoint) and not SEAL.exists(),"preflight")
    conf,docs,items,authorize=scope(checkpoint,store)
    code=[sha(Path(p)) for p in (__file__,bp.__file__,bp.plans.__file__)]
    approvals=[]
    for i,item in enumerate(items):
        authorize(item)
        key=digest(["shelf-packets-v1",code,bp.MANIFEST,BINDING,docs["books"][item["edition"]]])
        part=store.step("shelf-packets",key,lambda:approve(item,docs,authorize,checkpoint,store),lambda:authorize(item))
        check(part["access"]==item["access"] and part["count"]==item["kw"] and
              part["document"]==docs["books"][item["edition"]]["document"],"bind")
        approvals.append(dict(part,binding=conf["targets"][item["access"]]))
        print("sealed",i+1,item["access"],item["kw"],len(part["hashes"]),flush=True)
        time.sleep(.26)
    authorize(items[-1])
    check(len({p["document"] for p in approvals})==len(approvals),"duplicate_edition")
    summary={k:sum(p[k] for p in approvals) for k in ("cost","size","count")}
    pin=freeze(SEAL,dict(scope=bp.SHA,code=code,binding=BINDING,documents=approvals))
    print("receipt",pin,summary,max(p["largest"] for p in approvals),round(time.monotonic()-start,1))


if __name__=="__main__":
    safe(lambda:guarded("shelf-seal",seal))

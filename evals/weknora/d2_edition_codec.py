"""Read-only, one upstream codec process, no accounts, database writes, storage or model calls."""
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
import select
import subprocess
import time
import uuid

import d2_edition_plan as plans
from d2_discourse_plan import guarded
from d2_unseen import BASE,ST,SHA,sha,shelf,valid
from d2_prefix import safe
from pressure_guard import mac_level

MANIFEST="1311dae389a66656dce950d045ecf1c6a5ad88f85ecd2ac381f14e8b29c24004"
EXE=BASE/"edition-go-t56jGcVc/read"
BINARY="a5f1ef6b8b0ff753e3a4632dacef592339eb2b0d2dbfca93b5b3ac009e1f2589"
INPUTS=["8b133c1404ee81598737786f53c74fd9bb69280fd06b72bbbe865f9a99035b93",
        "0175eb3e195939fa7870c3568e124960ea64c62aefa320d9a5598a224cd7631c"]


@contextmanager
def codec(check):
    valid(not EXE.is_symlink() and sha(EXE)==BINARY and INPUTS==[sha(ST/"deploy/weknora/edition"/name)
          for name in ("edition.go","edition_test.go")],"changed codec")
    proc=subprocess.Popen(["/usr/bin/nice","-n","15",str(EXE),"-test.run=^TestSTLStream$","-test.timeout=0"],
        cwd=EXE.parent,env={"GOMAXPROCS":"1","GOMEMLIMIT":"192MiB","STL_BUNDLE_MODE":"local-pipe"},
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    try:
        def send(request):
            check()
            wire=json.dumps(request,ensure_ascii=False,separators=(",",":")).encode()+b"\n"
            valid(len(wire)<=8_000_000,"oversized batch")
            proc.stdin.write(wire)
            proc.stdin.flush()
            until=time.monotonic()+12
            while not select.select([proc.stdout],[],[],.25)[0]:
                check()
                valid(time.monotonic()<until,"timeout")
            answer=proc.stdout.readline(2_000_000)
            valid(answer.startswith(b"STL-RESULT "),"codec rejected")
            return json.loads(answer[11:])
        yield send
        proc.stdin.write(b'{"Finish":true}\n')
        proc.stdin.flush()
        valid(proc.wait(timeout=8)==0,"codec failed")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=8)
        proc.stdin.close()
        proc.stdout.close()


def edition(g,book,item,statuses,current,plan,check,send):
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval import edition_bundle as eb
    info=plan["info"]
    s=info["source"]
    valid(all(s[k]==book.source[k] for k in s) and info["text_hash"]==book.source["text_hash"],"revision")
    src=dict(Document=info["document"],Work=s["work"],Edition=s["edition"],Asset=s["asset"],
             Revision=s["rev"],Publication=s["revision"],Access=s["access"],TextHash=info["text_hash"],
             FileHash=book.source["asset_hash"],Model=info["model"],Count=info["expected"])
    parent=uuid.uuid5(uuid.NAMESPACE_URL,info["document"])
    def identity(window):
        return str(uuid.uuid5(parent,"window/"+window)) if window else ""
    def fresh():
        check()
        return plans.snapshot(g,item)
    def allowed(source):
        return source["access"] in statuses and all(item[k]==v for k,v in source.items())
    def verify(part):
        return plans.rows(g,item,book,info,check,part)
    originals=[r[0] for group in plan["groups"] for r in group["rows"]]
    valid(len(originals)==len(set(originals))==info["expected"],"missing window")
    bases=[]
    total=0
    for page in book.pages:
        bases.append(total)
        total+=len(page.text)+1
    stats=Counter()
    proof=[]
    for j in range(len(plan["groups"])):
        if not j%8:
            current()
        batch,part=eb.read_batch(plan,fresh,allowed,j,verify,check)
        entries=[]
        expected=[]
        for window,n,a,b,anchor,checksum,model_input in part:
            page=book.pages[n-1]
            i=stats["windows"]
            body=page.text[a:b]
            valid(digest(body)==checksum and originals[i]==window,"moved")
            pos=dict(Window=window,Anchor=anchor,Checksum=checksum,InputHash=model_input,Ordinal=i,
                     Offset=bases[n-1]+a,Segments=[dict(Page=n,Label=page.label,PageID=page.key,
                     PageHash=page.checksum,Start=a,End=b,Checksum=checksum)])
            prev=originals[i-1] if i else ""
            following=originals[i+1] if i+1<len(originals) else ""
            entries.append(dict(Position=pos,Fragments=[body],Previous=prev,Next=following))
            expected.append([identity(window),str(parent),identity(prev),identity(following),i,
                             pos["Offset"],pos["Offset"]+len(body),checksum,body.strip()!=body,len(body)])
            stats["windows"]+=1
            stats["trim"]+=body.strip()!=body
            stats["long"]+=len(body)>300
        packet=dict(Source=src,Entries=entries)
        response=send(packet)
        valid(response==expected,"changed order, identity or content")
        if j==0:
            valid(send(packet)==response,"unstable replay")
            stats["replayed"]+=len(part)
        proof.append([batch,digest(response)])
        stats["batches"]+=1
        valid(fresh()==info,"job changed")
    current()
    return dict(document=str(parent),batches=proof,counts=dict(stats),published=False,stored=False)


def run(check,store):
    from readonly import g
    from catalog.services.academic_reading import digest,authorized_volume
    from catalog.services.retrieval import edition_bundle as eb
    from catalog.services.retrieval.compiled_evidence import identity
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    items,statuses,current=shelf(check)
    manifest=store.get(MANIFEST)
    valid(digest(manifest)==MANIFEST and manifest["scope"]==SHA and manifest["code"]==
          [sha(Path(m)) for m in (plans.__file__,eb.__file__)] and manifest["upload_authorized"] is False,"manifest")
    levels=[]
    for _ in range(5):
        current()
        levels.append(mac_level())
        time.sleep(1)
    if levels.count(1)<2 or not set(levels)<={1,2}:
        store.event("edition-codec",MANIFEST,"deferred",levels=levels)
        raise InterruptedError("memory")
    valid(inactive() and not resident(check),"busy")
    t=time.monotonic()
    stats=Counter()
    receipts={}
    code=sha(Path(__file__))
    with codec(check) as send:
        for i,item in enumerate(items):
            if i and i%4==0:
                time.sleep(.4)
            current()
            ed=item["edition"]
            pointer=manifest["books"][ed]
            plan=store.get(pointer["key"])
            valid(identity(plan)==pointer["body"] and plans.snapshot(g,item)==plan["info"],"different edition")
            handle=digest(["codec-1",MANIFEST,code,BINARY,pointer])
            def execute():
                book=authorized_volume(item,statuses,check,raw_only=True)
                return edition(g,book,item,statuses,current,plan,check,send)
            result=store.step("edition-codec",handle,execute,current)
            valid(result["counts"]["windows"]==item["kw"] and not result["stored"] and
                  result["document"] not in receipts,"receipt")
            stats.update(result["counts"])
            receipts[result["document"]]=[handle,identity(result)]
            if not (i+1)%8:
                print("roundtrip",i+1,stats["windows"],flush=True)
    current()
    valid(len(receipts)==58 and stats["windows"]==150562 and stats["batches"]==1205,"lost batch")
    report=dict(books=receipts,counts=dict(stats),code=code,source=MANIFEST,codec=BINARY,stored=False)
    store.put(digest(report),report)
    print("codec",digest(report),dict(stats),round(time.monotonic()-t,2))


if __name__=="__main__":
    safe(lambda:guarded("edition-codec",run))

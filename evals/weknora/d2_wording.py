"""Compile only from existing, sealed naming and speech receipts. Recheck on live revisions."""
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic, sleep

from d2_discourse_plan import guarded
from d2_prefix import safe
from d2_unseen import BASE, SHA, sha, shelf, valid


def run(check,store):
    from catalog.services.academic_reading import authorized_volume, digest
    from catalog.services.retrieval import wording_passages as wp
    from catalog.services.retrieval.compiled_evidence import identity
    import context_desk as ctx
    t0=monotonic()
    items,statuses,current=shelf(check)
    naming=ctx.artifact(ctx.WORDING)
    speech=ctx.artifact(ctx.SPEECH)
    manifest=ctx.artifact(ctx.MANIFEST)
    code=[sha(Path(m.__file__)) for m in (wp,wp.speech,wp.context_names)]
    valid(naming["scope"]==speech["scope"]==manifest["scope"]==SHA and
          naming["code"]==code[2] and speech["code"][0]==code[1] and
          len(items)==len(speech["books"])==len(manifest["books"]),"stale pilot")
    books={}
    totals=Counter()
    terms=defaultdict(set)
    speech_keys=dict(zip(manifest["books"],speech["books"],strict=True))
    size=0
    for i,item in enumerate(items):
        if i and not i%4:
            sleep(.4)
        current()
        ed=item["edition"]
        book=authorized_volume(item,statuses,check,raw_only=True)
        locator=naming["books"][ed]
        source=ctx.artifact(locator["key"],locator["body"])
        voices=ctx.artifact(speech_keys[ed])
        job=digest(["wording-v1",code,wp.context.PROTOCOL,book.snapshot,locator["body"],speech_keys[ed]])
        data=store.step("wording",job,lambda:wp.compile_book(book,source,voices,check),current)
        valid(data["source"]==book.source and data["state"]=="unreviewed","wrong book")
        pointer=dict(key=job,body=identity(data))
        valid(ctx.artifact(job,pointer["body"])==data,"stale receipt")
        books[ed]=pointer
        size+=(BASE/"artifacts"/(job+".json")).stat().st_size
        rows=data["rows"]
        graph=wp.network(rows)
        totals.update(data["counts"])
        totals["editions"]+=1
        totals["empty"]+=not rows
        for j,r in enumerate(rows):
            if not j%32:
                check()
            if r["term"]:
                terms[r["term"]].add(item["work"])
            for role,(uid,spans) in r["roles"].items():
                ref=book.evidence(spans)
                valid(ref["id"]==uid and len(book.verify(ref))==len(spans),"changed evidence")
                totals["roles_verified"]+=1
            valid(graph.backlinks(r["id"]) and len(graph.affected([r["roles"]["context"][0]]))>=2,
                  "missing backlinks")
        if rows:
            for ids in ({r["origin"] for r in rows}, {r["roles"]["context"][0] for r in rows},
                        {r["roles"]["term" if r["term"] else "speaker"][0] for r in rows}):
                valid(not wp.network(rows,ids).nodes,"withdrawal incomplete")
            valid(wp.network(rows).nodes==graph.nodes,"recovery")
            totals["withdrawal_restore"]+=1
        current()
        if (i+1)%12==0:
            print("verified",i+1,flush=True)
    totals.update(spellings=len(terms),multi_work=sum(len(ws)>1 for ws in terms.values()))
    valid(totals["speech"]==speech["counts"]["positions"]==663 and
          totals["naming"]==naming["counts"]["frames"]==1597 and
          totals["spellings"]==naming["counts"]["spellings"] and
          totals["multi_work"]==naming["counts"]["named_in_multiple"]==42,"coverage")
    data=dict(books=books,scope=SHA,speech=ctx.SPEECH,naming=ctx.WORDING,code=code,protocol=wp.context.PROTOCOL,
              counts=dict(totals),state="unreviewed",model_calls=0)
    current()
    store.put(digest(data),data)
    valid(ctx.artifact(digest(data))==data,"unreadable")
    print("wording",digest(data),dict(totals),size,round(monotonic()-t0,2))


if __name__=="__main__":
    safe(lambda:guarded("wording",run))

"""Build a source-linked, privately scoped person index from existing wiki and passage receipts."""
from collections import Counter,defaultdict
from hashlib import sha256
import os
from pathlib import Path
import time

from d2_work import desk,BASE,TrialGuard,shelf
from d2_verify import SNAPSHOTS
from d2_voice_control import protection
from deep_read import SHA


def run(check):
    items,statuses,scope=shelf(check)
    import context_desk as ctx
    from catalog.services.academic_reading import authorized_volume,ensure,digest
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.retrieval import speaker_index as si
    from theory_jobs import Archive
    works={item["work"] for item in items}
    index=MentionIndex(vocabulary(works))
    guide=ctx.artifact(ctx.MANIFEST)
    links=ctx.artifact(SNAPSHOTS["links"])
    speech=ctx.artifact(ctx.SPEECH)
    ensure(index.fingerprint==guide["lexicon"]==links["lexicon"] and
           SHA==guide["scope"]==speech["scope"]==links["scope"] and
           speech["guide"]==ctx.MANIFEST and speech["links"]==SNAPSHOTS["links"],"changed_sources")
    counts=Counter()
    entries,identities={},defaultdict(set)
    frame_ids=set()
    bucket=Counter()
    start=time.monotonic()
    with Archive(BASE/"artifacts") as store:
        for i,(item,link_key,frame_key) in enumerate(zip(items,links["keys"],speech["books"],strict=True)):
            scope()
            if i and i%4==0:
                time.sleep(.35)
                ensure(index.fingerprint==MentionIndex(vocabulary(works)).fingerprint,"changed_terms")
            ed=item["edition"]
            book=authorized_volume(item,statuses,check,raw_only=True)
            p=guide["books"][ed]
            compiled=si.compile_volume(book,ctx.artifact(p["key"],p["body"]),
                    ctx.artifact(link_key),ctx.artifact(frame_key),index.entries,check)
            positions=compiled["positions"]
            ensure(list(si.collect([compiled],{ed:item},index.fingerprint))==positions and
                   not list(si.collect([compiled],{},index.fingerprint)),"scope_leak")
            counts.update(editions=1,nonempty=bool(positions),positions=len(positions),
                          graph_nodes=si.validate_graph(positions),withdrawals=bool(positions))
            for pos in positions:
                bucket[pos["category"]]+=1
                counts["frame_mention_links"]+=len(pos["frames"])
                frame_ids.update(f["id"] for f in pos["frames"])
                counts["cross_cut"]+=pos["cut"]!=pos["end"]
                identities[pos["identity"]].add(item["work"])
            scope()
            key=digest(compiled)
            store.put(key,compiled)
            entries[ed]=key
            del book,compiled,positions
        counts["linked_frames"]=len(frame_ids)
        ensure(counts["editions"]==58 and counts["linked_frames"]==speech["counts"]["mention_linked"]
               and index.fingerprint==MentionIndex(vocabulary(works)).fingerprint,"partial_reconciliation")
        counts.update(identities=len(identities),across=sum(len(x)>1 for x in identities.values()))
        record=dict(guide=ctx.MANIFEST,speech=ctx.SPEECH,links=SNAPSHOTS["links"],scope=SHA,
                    code=sha256(Path(si.__file__).read_bytes()).hexdigest(),lexicon=index.fingerprint,
                    books=entries,counts=dict(counts),categories=dict(bucket),approved=False)
        receipt=digest(record)
        scope()
        store.put(receipt,record)
        size=sum((BASE/"artifacts"/(k+".json")).stat().st_size for k in [*entries.values(),receipt])
    return receipt,dict(counts),dict(bucket),size,round(time.monotonic()-start,2)


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"person-index") as monitor:
        print(run(lambda:protection(monitor.check)))

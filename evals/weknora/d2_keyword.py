"""Read-only diagnostic of the existing sparse channel, without any model calls."""
from hashlib import sha256
import json
import os
import statistics
import time
from deep_read import BASE, SHA, SHELF
from d2_exam import freeze, fingerprint
from d2_inventory import read_locked
from pressure_guard import TrialGuard


def run(guard):
    from readonly import g
    from catalog.services import discovery_projection as dp
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.academic_reading import ensure
    from research_tasks import check_scope,locations,address
    from theory_jobs import Archive
    raw=SHELF.read_bytes()
    shelf=json.loads(raw)
    ensure(sha256(raw).hexdigest()==SHA and str(g.pk)==shelf["generation"],"changed_scope")
    items=shelf["items"]
    authorized={x["edition"]:x for x in items}
    expected={x["scope"] for x in items}
    status=viewer_access_statuses(authenticated=True)
    def current():
        guard()
        check_scope(g,status,items)
    current()
    plan=read_locked("study-v1.json","a4bda37d86439b3ef1262c785d210cc259d3bc918d672f08bcb3008ca19c003d")
    queries=read_locked("location-v1.json",plan["location"])
    ensure(len(queries)==len(items)==58 and plan["scope"]==SHA,"changed_study")
    idx=dp.verify_generation_index(g)
    results={}
    with Archive(BASE/"artifacts") as store:
        for key,q in queries.items():
            current()
            def fetch():
                ctx=dict(generation=g,verify_generation_index=True)
                start=time.monotonic()
                result=dp.discovery_candidates(q,"passages",{"_baseline":True,"_keyword_only":True},
                    status,limit=100,request_context=ctx)
                ms=round((time.monotonic()-start)*1000,3)
                ensure(set(ctx["passage_scopes"])==expected and not result.get("dense") and
                       result["version"]==str(g.pk) and not result.get("warnings"),"unexpected_backend")
                records=[address(loc) for _,loc in locations(result["sparse"],status,authorized)]
                ensure(len(records)==len(result["sparse"]),"missing_source")
                return dict(ms=ms,records=records)
            results[key]=store.step("keyword",fingerprint(["keyword-v1",idx["updatedAt"],key,q]),fetch,current)
            time.sleep(.15)
        current()
        ensure(idx==dp.verify_generation_index(g),"index_changed")
        seal=freeze(BASE/"keyword-v1-locked.json",dict(queries=plan["location"],scope=SHA,results=results))
        refs=read_locked("location-key-v1.json",plan["references"])
        ranks=[]
        for key,row in results.items():
            target=refs[key]
            part,=target["segments"]
            ranks.append(next((i for i,loc in enumerate(row["records"],1)
                               if loc["edition"]==target["edition"] and loc["revision"]==target["rev"]
                               and any(seg["page_number"]==part["page_number"] and
                                       seg["start"]<=part["start"]<part["end"]<=seg["end"]
                                       for seg in loc["segments"])),None))
        latencies=sorted(x["ms"] for x in results.values())
        summary=dict(seal=seal,cases=len(ranks),hit1=ranks.count(1),
                     hit20=sum(n is not None and n<=20 for n in ranks),
                     in100=sum(n is not None for n in ranks),
                     p50=statistics.median(latencies),p95=latencies[55])
        freeze(BASE/"keyword-v1-summary.json",summary)
        print(summary)


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"stl-sparse") as guard:
        run(guard.check)

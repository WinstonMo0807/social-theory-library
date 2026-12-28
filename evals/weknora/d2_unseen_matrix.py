"""Query-only arm of the paired trial. Never load origins, pair labels or judgment files here."""
import os
import sys
import time

from d2_unseen import BASE, OLD, LIVE, ST, ROOT, locked, key, freeze, pin, valid, shelf
from d2_compare import SHELF
from d2_voice_cycle import resident
from pressure_guard import mac_level


def retrieve(check,data,seal):
    os.environ.update(D=str(OLD),LIVE=str(LIVE),CASE=str(SHELF.parent))
    sys.path.insert(0,str(OLD))
    import source_graph as prior
    items,access,scope = shelf(check)
    from django.test import override_settings
    from theory_jobs import Archive
    from theory_matrix import trial
    from edition_probe import vectors
    from catalog.services.retrieval.theory_graph import TheoryGraph

    queries = locked("queries.json",data["questions"])
    valid(len(queries) == 24 and all(key(["trial-2",q]) == k for k,q in queries.items()), "queries")
    g,expected,statuses,rt,dp,idx = prior.catalog()
    valid(expected == items and access == statuses and prior.inactive() and prior.run == OLD
          and prior.live == LIVE and prior.st == ST and
          prior.read(LIVE/"index.json")["updated"] == idx["updatedAt"],"wrong pilot")
    os.chdir(OLD)
    packets,pages = prior.material(items,check)
    graph = TheoryGraph(packets,pages,{i["edition"]:i["revision"] for i in items})
    valid(graph.export() == prior.read(OLD/"relations.json"),"graph drift")
    handles = {k:key(["paired-retrieval-1",seal,k,idx["updatedAt"]]) for k in queries}
    def current():
        scope()
        valid(dp.verify_generation_index(g) == idx,"index drift")
    with Archive(BASE/"artifacts") as store:
        pending = [(i,k) for i,k in enumerate(queries) if store.get(handles[k]) is None]
        for start in range(0,len(pending),4):
            current()
            valid(prior.inactive() and not resident(check) and data["code"] == pin(check),"busy or changed")
            readings = []
            for _ in range(5):
                check()
                readings.append(mac_level())
                time.sleep(1)
            if readings.count(1) < 2 or not set(readings) <= {1,2}:
                store.event("paired-matrix",seal,"deferred",levels=readings)
                raise InterruptedError("headroom")
            with prior.engine(check) as request, override_settings(CACHES={
                    "default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}}):
                valid(request(Op="count") == sum(i["kw"] for i in items) == 150562,"vector count")
                for i,qid in pending[start:start+4]:
                    q = queries[qid]
                    def compare():
                        t0 = time.monotonic()
                        vector,tokens = vectors([(qid,q)],g,check)
                        ms = round((time.monotonic()-t0)*1000,2)
                        result = trial(q,g,items,statuses,request,check,graph,vector[qid],i%2==1)
                        valid(request(Op="count") == 150562,"count changed")
                        return dict(query=qid,seal=seal,embedding_ms=ms,tokens=tokens,**result)
                    store.step("paired-matrix",handles[qid],compare,current)
                    time.sleep(.4)
            valid(prior.inactive(),"shutdown")
            print("retrieved",len(queries)-len(pending)+min(start+4,len(pending)),flush=True)
        current()
        valid(data["code"] == pin(check),"program drift")
        entries = {}
        for qid,handle in handles.items():
            row = store.get(handle)
            valid(row and row["query"] == qid and row["seal"] == seal and
                  set(row["arms"]) == set("ABCD"),"incomplete")
            entries[qid] = [handle,key(row)]
        print("results sealed",freeze(ROOT/"results.json",dict(seal=seal,entries=entries)))

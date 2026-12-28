"""Frozen five-way study. No knowledge inputs, titles or proof keys in the question file."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback

from deep_read import BASE, ROOT, SHA, SHELF, desk
from d2_exam import freeze
from d2_inventory import read_locked
from pressure_guard import TrialGuard, mac_level

OLD=ROOT/"theory-wiki-20261224"
LIVE=ROOT/"standard-live-20261224"
ST=Path(__file__).resolve().parents[2]
V1="69991bd8aba977dcc6853e23bf850479afbb669947eb0a4640c923eab6617be4"
STUDY="a4bda37d86439b3ef1262c785d210cc259d3bc918d672f08bcb3008ca19c003d"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def fingerprint(guard):
    old=read_locked(OLD/"four-seal.json",V1)
    for name,expected in old.items():
        guard()
        if sha(Path(name))!=expected:
            raise ValueError("earlier arm changed")
    plan=read_locked("study-v1.json",STUDY)
    if plan["scope"]!=SHA or sha(SHELF)!=SHA or sha(BASE/"questions-v1.json")!=plan["questions"]:
        raise ValueError("changed study")
    core=ST/"api/catalog/services"
    trial=Path(__file__).resolve().parent
    paths=[*core.glob("academic_*.py"),core/"retrieval/academic_rank.py",core/"knowledge_compilation_plan.py",
           trial/"deep_jobs.py",trial/"deep_read.py",trial/"d2_work.py",trial/"d2_compare.py",
           trial/"d2_exam.py",trial/"d2_assess.py",trial/"d2_inventory.py",trial/"pressure_guard.py",trial/"review_queue.py"]
    return dict(history=V1,study=STUDY,source={str(p.relative_to(ST)):sha(p) for p in paths})


def treatment(data,query,nodes,items):
    from catalog.services.retrieval.academic_rank import reorder_evidence
    from catalog.services.academic_reading import ensure
    allowed={(i["edition"],i["rev"],i["revision"]) for i in items}
    before=data["arms"]["C"]
    ids=data["ids"]
    refs=data["refs"]
    now=time.monotonic()
    after,links=reorder_evidence(query,before,refs,nodes,allowed,reserves=ids["W_pool"])
    ensure(len(after)==len(set(after))==len(before) and (not before or before[0]==after[0])
           and set(after)<=set(before+ids["W_pool"]) and
           all((refs[a]["edition"],refs[a]["revision"])==(refs[b]["edition"],refs[b]["revision"])
               for a,b in zip(before,after)),"changed_scope")
    more={k:v for k,v in links.items() if k not in after}
    links={k:v for k,v in links.items() if k in after}
    data["arms"]["D2"]=after
    data["times"]["D2_delta_ms"]=round((time.monotonic()-now)*1000,3)
    data["annotations"]=dict(on_page=links,unshown=more,
        changed=sum(k!=j for k,j in zip(before,after)),pool_unchanged=True,
        entered=sorted(set(after)-set(before)),displaced=sorted(set(before)-set(after)))
    return data


def candidates(items,access,model,store,check,scope):
    """Rebind each unit against the current pages. Never substitute shallow-D or mentions."""
    from d2_work import volume
    from deep_jobs import current_readings
    from catalog.services.academic_reading import ensure,digest
    nodes=[]
    coverage=[]
    for item in items:
        book,plan=volume(item,access,store,check,scope)
        readings,units=current_readings(book,plan,model,store,scope)
        held={i for i,r in readings.items() if r["status"] in ("待补读","原文异常")}
        eligible=[u["id"] for i,r in readings.items() if i not in held for u in r["units"]
                  if not u["review_flags"] and u["voice"]!="未明"]
        nodes.extend(units[k] for k in eligible)
        coverage.append(dict(edition=item["edition"],revision=item["revision"],windows=len(plan["parts"]),
            read=len(readings),holds=len(held),units=len(eligible),input_hash=digest(readings)))
    ensure(len(coverage)==58 and len(nodes)==len({u["id"] for u in nodes}),"unit_coverage")
    return nodes,coverage


def run(check,preflight,limit,augment):
    code=fingerprint(check)
    os.environ.update(D=str(OLD),LIVE=str(LIVE),CASE=str(SHELF.parent))
    sys.path.insert(0,str(OLD))
    import source_graph as prior
    from d2_work import shelf
    items,access,scope=shelf(check)
    from catalog.services.academic_reading import ensure,digest
    from theory_jobs import Archive
    from theory_matrix import trial
    from edition_probe import vectors
    from django.test import override_settings
    from catalog.services.retrieval.theory_graph import TheoryGraph
    from catalog.services.retrieval.weknora import require
    from theory_local import Local

    g,expected,statuses,rt,dp,idx=prior.catalog()
    ensure(expected==items and access==statuses and prior.inactive() and
           prior.read(LIVE/"index.json")["updated"]==idx["updatedAt"],"pilot_changed")
    ensure(prior.run==OLD and prior.live==LIVE and prior.st==ST,"location")
    with Archive(BASE/"artifacts") as store:
        # This reads only the installed tag list, never preloads a model.
        client=Local(check,lambda _:None)
        model=client.digest
        client.http.close()
        if preflight:
            result=dict(books=len(items),indexed=sum(i["kw"] for i in items),frozen=True,
                        calls=0,model_identified=True)
            print(result)
            return result
        levels=[]
        for _ in range(5):
            check()
            levels.append(mac_level())
            time.sleep(1)
        if levels.count(1)<2 or not set(levels)<={1,2}:
            store.event("matrix",STUDY,"deferred",levels=levels)
            raise InterruptedError("idle_required")
        stamp=freeze(BASE/"matrix-v1.json",dict(code=code,model=model,index=idx["updatedAt"],
            study=STUDY,protocol="same-book-positions",depth=20,query_limit=100,rerank_limit=32))
        questions=read_locked("questions-v1.json",read_locked("study-v1.json",STUDY)["questions"])
        ensure(len(questions)==40,"count")
        keys=[digest(["trial",stamp,k]) for k in questions]
        missing=[i for i,k in enumerate(keys) if store.get(k) is None]
        def current():
            scope()
            ensure(dp.verify_generation_index(g)==idx and fingerprint(check)==code,"changed")
        if augment:
            from matched_shelf import verified
            ensure(not missing,"need_four_arms")
            nodes,coverage=candidates(items,access,model,store,check,scope)
            if not nodes or any(r["read"]!=r["windows"] or r["holds"] for r in coverage):
                store.put(digest(coverage),coverage)
                raise InterruptedError("incomplete_d2")
            lock=freeze(BASE/"matrix-v1-d2.json",dict(base=stamp,coverage=coverage))
            authorized={v["edition"]:v for v in items}
            treated=[]
            spent=0
            for ordinal,item in enumerate(keys):
                key=digest(["augment",lock,item])
                if store.get(key) is None:
                    if spent>=limit:
                        continue
                    base=store.get(item)
                    question=list(questions)[ordinal]
                    ensure(base["key"]==question and base["seal"]==stamp,"wrong_question")
                    current()
                    pool=base["ids"]["W_pool"]+base["arms"]["C"]
                    refs=verified(g,pool,access,authorized,check)
                    ensure(all(v==base["refs"][k] for k,v in refs.items()),"stale_passage")
                    data=treatment(base,questions[question],nodes,items)
                    row=dict(key=question,seal=lock,base=item,ranking=data["arms"]["D2"],
                             annotations=data["annotations"],ms=data["times"]["D2_delta_ms"])
                    current()
                    store.put(key,row)
                    spent+=1
                treated.append(key)
            current()
            if len(treated)==len(keys):
                freeze(BASE/"matrix-v1-d2-complete.json",dict(seal=lock,keys=treated))
            return dict(questions=len(treated),pending=len(keys)-len(treated))
        if missing:
            os.chdir(OLD)
            packets,pages=prior.material(items,check)
            graph=TheoryGraph(packets,pages,{i["edition"]:i["revision"] for i in items})
            require(graph.export()==prior.read(OLD/"relations.json"))
            with prior.engine(check) as request,override_settings(CACHES={
                    "default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}}):
                ensure(request(Op="count")==sum(i["kw"] for i in items)==150562,"count")
                for i in missing[:limit]:
                    key=list(questions)[i]
                    q=questions[key]
                    def compare():
                        start=time.monotonic()
                        vs,tokens=vectors([(key,q)],g,check)
                        ms=round(1000*(time.monotonic()-start),2)
                        data=trial(q,g,items,statuses,request,check,graph,vs[key],i%2==1)
                        ensure(request(Op="count")==150562,"count")
                        return dict(key=key,seal=stamp,tokens=tokens,embedding_ms=ms,**data)
                    store.step("four-arms",keys[i],compare,current)
                    time.sleep(.4)
        current()
        written=[k for k in keys if store.get(k) is not None]
        if len(written)==40:
            freeze(BASE/"matrix-v1-complete.json",dict(seal=stamp,keys=keys))
        result=dict(questions=len(written),pending=len(keys)-len(written))
        print(result)
        return result


if __name__=="__main__":
    os.umask(0o077)
    cli=argparse.ArgumentParser()
    mode=cli.add_mutually_exclusive_group()
    mode.add_argument("--preflight",action="store_true")
    mode.add_argument("--augment",action="store_true")
    cli.add_argument("--limit",type=int,choices=range(1,5),default=1)
    args=cli.parse_args()
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE,"d2-compare") as monitor:
            def guard():
                monitor.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator")
            counts=run(guard,args.preflight,args.limit,args.augment)
        desk.record(BASE,"compare","snapshot" if args.preflight else "finished_batch",counts)
    except Exception as exc:
        state="deferred" if str(exc)=="idle_required" else "paused" if isinstance(exc,InterruptedError) else "failed"
        desk.record(BASE,"compare",state,{})
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-6:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

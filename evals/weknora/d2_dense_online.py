"""Loopback-only trial. Reuse the existing one-login operation and rollback."""
from collections import Counter
import json
import os
from pathlib import Path
import time
import traceback
from unittest.mock import patch

import d2_console as console
import d2_focus_live as focus
from d2_voice_cycle import resident
from d2_console import ROOT, BASE, TrialGuard, desk, log, check

BUILD=BASE/"dense-live-Pz3GT61O"/"WeKnora.trial"
PIN="6db45bfbc21423e06713e5b7df71ca0d376e95f53e91e2f8c9a9b4d2c9d30af5"


def counters(path,offset):
    rows=[]
    with path.open("rb") as f:
        f.seek(offset)
        for line in f:
            if b"STL_DENSE_V1 " in line:
                fields=line.split(b"STL_DENSE_V1 ",1)[1].split()
                check(len(fields)==5 and all(x.isdigit() for x in fields),"bad_counter")
                kb,docs,dim,k,width=map(int,fields)
                check((kb,docs,dim)==(1,628,384) and 1<=k<=500 and
                      width==min(1024,max(128,k*4)),"different_scope")
                rows.append((k,width))
    return rows


def verify(client,folder,g,scopes,added,guard,sample):
    from edition_probe import (prepare,select,vectors,validate_refs,wk_results,summarize,
                               active_generation)
    sources,bindings=prepare(g,scopes,added)
    probes=select(sources)
    check(len(sources)==len(bindings)==628 and client.kb==added["kb"] and
          len(probes)==20,"current_sample")
    api=ROOT/"logs/api.log"
    usage=ROOT/"usage.jsonl"
    before=usage.stat().st_size
    offset=api.stat().st_size
    records=[]
    tokens=0
    for start in range(0,len(probes),4):
        guard()
        batch=probes[start:start+4]
        check(prepare(g,scopes,added)[0]==sources and not resident(guard),"preflight")
        encoded,amount=vectors(batch,g,guard)
        tokens+=amount
        for i,(target,q) in enumerate(batch,start):
            check(active_generation()==g and len(encoded[target])==384,"generation")
            order=["wk_vector","wk_hybrid"]
            for route in (order[::-1] if i%2 else order):
                guard()
                params=dict(query_text=q,knowledge_ids=list(bindings),match_count=20,
                            query_embedding=encoded[target])
                if route=="wk_vector":
                    params["disable_keywords_match"]=True
                t=time.monotonic()
                reply=client.request("POST",f"knowledge-bases/{client.kb}/hybrid-search",json=params)
                elapsed=round(1000*(time.monotonic()-t),2)
                refs=wk_results(reply,bindings)
                check(refs is not None and len(refs)<=20,"missing_results")
                validate_refs(refs,sources)
                ids=[r["id"] for r in refs]
                row=dict(route=route,ordinal=i,verified=len(ids),ms=elapsed,
                         rank=ids.index(target)+1 if target in ids else 0,status="ok" if ids else "empty")
                with (folder/"wide.jsonl").open("a") as f:
                    print(json.dumps(row),file=f)
                records.append(row)
                guard()
                time.sleep(.35)
            if i==0:
                check(len(counters(api,offset))==2,"not_active")
        seen=counters(api,offset)
        log(folder,"vector_batch",questions=start+len(batch),calls=len(seen))
        check(sample("dense_read") and len(seen)==len(records) and
              usage.stat().st_size==before and prepare(g,scopes,added)[0]==sources,"drift")
    log(folder,"dense_control",summary=summarize(records),tokens=tokens,
        widths=[[k,w,count] for (k,w),count in Counter(seen).items()])


def main():
    os.umask(0o077)
    desk.verify_directory(BASE)
    folder=BASE/("console-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder.name,flush=True)
    try:
        with TrialGuard(folder,"dense-online") as monitor:
            def guard():
                monitor.check()
                if desk.request(BASE)!="release":
                    raise InterruptedError("operator")
            guard()
            check(not resident(guard),"runtime_busy")
            # The frozen browser and console still own the lock, backup, launch and shutdown.
            with patch.multiple(console,FOCUS_BUILD=BUILD,FOCUS_SHA=PIN),patch.object(focus,"verify",verify):
                console.trial(folder,guard,focus_probe=True)
        log(folder,"dense_finished",controls=20)
    except Exception as exc:
        log(folder,"pause" if isinstance(exc,InterruptedError) else "error",kind=type(exc).__name__,
            where=[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-6:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)


if __name__=="__main__":
    main()

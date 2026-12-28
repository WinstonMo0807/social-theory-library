"""Second held-out sample. Keep the original study and engine intact.
Precompute only the new sparse branch, then replay it instead of the old
patch before the same STL rerank and graph. No targets in either search step.
"""
import argparse
from contextlib import contextmanager
from pathlib import Path
import time
from unittest.mock import patch

import d2_unseen as paired
import d2_unseen_matrix as matrix
import d2_unseen_score as scoring
import d2_prefix
from d2_prefix import context, engine, safe, SEAL
from d2_unseen import (BASE, ST, ROOT as FIRST, desk, protection, TrialGuard, freeze, key, sha, valid)

PILOT = BASE/"paired-source-2"
ROOT = BASE/"paired-source-2b"
PROBE = BASE/"focus-go-QUUd62fl/probe"
DIGEST = "fb2ab9eedb842194ca48c528561219f49802bd5c1a50f82ead4806ee4d7e3e99"
OLD_SEAL = "6d572b252cdc1ffe3086cd021af78edb1e9fcfd21163491f8e689477d067d983"
original_pin = paired.pin


def pin(check):
    src = ST/"deploy/weknora/keyword"
    files = [Path(__file__),Path(__file__).with_name("d2_prefix.py"),src/"overlay.py",
             src/"focus_overlay.py",src/"stl_keyword.go",src/"focus.go",src/"focus_probe_test.go",
             src/"focus_test.go"]
    valid(sha(PROBE)==DIGEST,"probe")
    return key(["focus-bound",original_pin(check),SEAL,DIGEST,[sha(p) for p in files]])


def amend(check):
    """Carry over the exact sealed inputs without extra inference or a selection step."""
    src=ST/"deploy/weknora/keyword"
    saved=d2_prefix.PROBE.parent/"original"
    files=[saved/"d2_focus.py",saved/"d2_prefix.py",src/"overlay.py",
           saved/"focus_overlay.py",src/"stl_keyword.go",saved/"focus.go",
           saved/"focus_probe_test.go",saved/"focus_test.go"]
    old=key(["focus-v1",original_pin(check),SEAL,d2_prefix.DIGEST,[sha(p) for p in files]])
    with patch.object(paired,"ROOT",PILOT):
        data=paired.locked("seal.json",OLD_SEAL)
        plan=paired.locked("plan.json",data["plan"])
        valid(data["code"]==plan["code"]==old and not (PILOT/"results.json").exists(),"drift")
    code=pin(check)
    for name,stamp in (("origins.json",plan["answers"]),("pairs.json",data["pairs"]),
                       ("queries.json",data["questions"])):
        source=PILOT/name
        check()
        valid(not source.is_symlink() and sha(source)==stamp,"changed file")
        copy=ROOT/name
        if not copy.exists():
            with copy.open("xb") as f:
                f.write(source.read_bytes())
        valid(not copy.is_symlink() and sha(copy)==stamp,"copy drift")
    revised=freeze(ROOT/"plan.json",dict(plan,code=code,former=data["plan"],change="bounded majority"))
    print("amended",revised,freeze(ROOT/"seal.json",dict(data,code=code,plan=revised,former=OLD_SEAL)))


def previous():
    with patch.object(paired,"ROOT",FIRST):
        first = paired.locked("seal.json",SEAL)
        earlier = paired.original()+[paired.canonical(q) for q in
                                     paired.locked("queries.json",first["questions"]).values()]
    return earlier


def select(check):
    # Exclude all works in the first sample from selection, never from retrieval.
    # Override the sampling iterator only, original shelf() still checks all scopes.
    with patch.object(paired,"ROOT",FIRST):
        seal=paired.locked("seal.json",SEAL)
        prior=paired.locked("plan.json",seal["plan"])
        excluded={v["line"]["work"] for v in paired.locked("origins.json",prior["answers"]).values()}
    all_items,access,scope=paired.shelf(check)
    keep=[item for item in all_items if item["work"] not in excluded]
    valid(len(excluded)==12 and 0<len(keep)<=46,"excluded works")
    print("eligible editions",len(keep),flush=True)
    with patch.object(paired,"shelf",lambda _: (keep,access,scope)):
        paired.select(check)


def branch(check,monitor,data,seal):
    prior,g,items,access,current=context(check)
    from matched_shelf import verified
    from theory_jobs import Archive
    queries=paired.locked("queries.json",data["questions"])
    valid(len(queries)==24 and all(key(["trial-2",q])==k for k,q in queries.items()),"queries")
    allowed={i["edition"]:i for i in items}
    handles={k:key(["focus-v1",seal,k]) for k in queries}
    with Archive(BASE/"artifacts") as store:
        todo=[k for k,h in handles.items() if store.get(h) is None]
        for start in range(0,len(todo),4):
            current()
            valid(data["code"]==pin(check),"drift")
            with engine(prior,check,monitor) as request:
                for qid in todo[start:start+4]:
                    def capture():
                        reply=request(Query=queries[qid],Allowed=sorted(allowed))
                        ids=set()
                        for name in ("original","patched","focused"):
                            batch=reply[name]
                            valid(len(set(batch))==len(batch)<=100,"duplicate")
                            ids.update(batch)
                        valid(verified(g,ids,access,allowed,check).keys()==ids,"unverified")
                        return dict(reply,query=qid,seal=seal)
                    store.step("focused",handles[qid],capture,current)
                    time.sleep(.4)
            print("focused",len(queries)-len(todo)+min(start+4,len(todo)),flush=True)
        current()
        entries={}
        for qid,handle in handles.items():
            row=store.get(handle)
            valid(row and row["query"]==qid and row["seal"]==seal,"entry")
            entries[qid]=[handle,key(row)]
        print("branch sealed",freeze(ROOT/"branch.json",dict(seal=seal,entries=entries)))


def replace_branch(raw,extra):
    ids=raw["ids"]
    valid(all(ids[k]==extra[k] for k in ("original","patched")),"repository drift")
    # No fused order from the old patch can enter the new pipeline.
    ids.pop("candidate",None)
    ids["previous"]=ids["patched"]
    ids["patched"]=extra["focused"]
    raw["us"]["focused"]=extra["focused_us"]
    return raw


def retrieve(check,data,seal,signature):
    prior,g,items,access,current=context(check)
    from theory_jobs import Archive
    index=paired.locked("branch.json",signature)
    valid(index["seal"]==seal and set(index["entries"])==set(
        paired.locked("queries.json",data["questions"])),"wrong branch")
    loader=prior.engine
    @contextmanager
    def combined(guard):
        with loader(guard) as request, Archive(BASE/"artifacts") as store:
            def lookup(**params):
                if params["Op"]=="count":
                    return request(**params)
                valid(params["Op"]=="search" and params["Allowed"]==sorted(
                    i["edition"] for i in items),"scope")
                qid=key(["trial-2",params["Query"]])
                handle,digest=index["entries"][qid]
                extra=store.get(handle)
                valid(key(extra)==digest and extra["query"]==qid and extra["seal"]==seal,"tamper")
                return replace_branch(request(**params),extra)
            yield lookup
    with patch.object(prior,"engine",combined):
        matrix.retrieve(check,data,seal)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("mode",choices=["select","formulate","amend","branch","retrieve","score"])
    cli.add_argument("--pin")
    cli.add_argument("--branch")
    cli.add_argument("--results")
    args=cli.parse_args()
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    with TrialGuard(ROOT,"focus-"+args.mode) as monitor, \
            patch.multiple(paired,ROOT=ROOT,pin=pin),patch.multiple(matrix,ROOT=ROOT,pin=pin), \
            patch.multiple(scoring,ROOT=ROOT,pin=pin):
        def check():
            protection(monitor.check)
        if args.mode=="amend":
            return amend(check)
        if args.mode in ("select","formulate"):
            prior=previous()
            with patch.object(paired,"original",lambda:list(prior)):
                if args.mode=="select":
                    return select(check)
                plan=paired.locked("plan.json",args.pin)
                valid(plan["code"]==pin(check),"drift")
                return paired.formulate(check,plan)
        data=paired.locked("seal.json",args.pin)
        valid(data["code"]==pin(check),"drift")
        if args.mode=="branch":
            with patch.multiple(d2_prefix,PROBE=PROBE,DIGEST=DIGEST):
                return branch(check,monitor,data,args.pin)
        if args.mode=="retrieve":
            return retrieve(check,data,args.pin,args.branch)
        return scoring.score(check,data,args.pin,args.results)


if __name__=="__main__":
    safe(main)

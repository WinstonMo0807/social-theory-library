"""Third held-out comparison. New works for sampling, the same whole shelf for retrieval."""
import argparse
from pathlib import Path
from unittest.mock import patch

import d2_prefix as driver
import d2_unseen as paired
import d2_unseen_matrix as matrix
import d2_unseen_score as scoring
import d2_dense as control
from d2_unseen import BASE,ST,sha,valid,key,desk,shelf,TrialGuard,protection,canonical


ROOT=BASE/"paired-source-3"
PROBE=BASE/"matrix-go-FD1rrTbi/probe"
DIGEST="0e0eb8d31e38bdb365124a165ec75596df34deb7fa25372d6ee1c6363e054fa5"
old_pin=paired.pin
original_scores=scoring.hits


def pin(check):
    valid(sha(PROBE)==DIGEST,"matrix binary")
    # control.fingerprint also checks the original input and both earlier pilots.
    with patch.object(paired,"pin",old_pin):
        prior=control.fingerprint(check)
    return key([prior,sha(Path(__file__)),DIGEST,sha(ST/"deploy/weknora/keyword/matrix_overlay.py")])


def unused(check):
    questions=paired.original()
    excluded=set()
    for name,sig in control.BATCHES.items():
        check()
        path=BASE/name
        scores=control.locked(path/"scores.json",sig)
        seal=control.locked(path/"seal.json",scores["seal"])
        plan=control.locked(path/"plan.json",seal["plan"])
        for row in control.locked(path/"origins.json",plan["answers"]).values():
            excluded.add(row["line"]["work"])
        questions.extend(canonical(q) for q in control.locked(path/"queries.json",seal["questions"]).values())
    valid(len(excluded)==24 and len(questions)==179,"history")
    return excluded,questions


def hits(record,target):
    # The original scorer shares the vector branch between B and C. Only B
    # uses the upstream default here. Never replace the other arms' raw pool.
    values=original_scores(record,target)
    ids=record["ids"]
    valid(len(ids["native_dense"])==len(ids["dense"])==100,"short vectors")
    raw=ids["original"]+ids["native_dense"]
    values["B"]["raw"]=any(scoring.contains(record["refs"][i],target["passage"]) for i in raw)
    return values


def retrieve(check,monitor,data,seal):
    prior,*_=driver.context(check)
    def isolated(guard):
        return driver.engine(prior,guard,monitor)
    with patch.object(prior,"engine",isolated),patch.multiple(driver,PROBE=PROBE,DIGEST=DIGEST):
        matrix.retrieve(check,data,seal)


def run():
    cli=argparse.ArgumentParser()
    cli.add_argument("mode",choices=("select","formulate","retrieve","score"))
    cli.add_argument("--pin")
    cli.add_argument("--results")
    args=cli.parse_args()
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    with TrialGuard(ROOT,"third-"+args.mode) as monitor,patch.multiple(paired,ROOT=ROOT,pin=pin), \
            patch.multiple(scoring,ROOT=ROOT,pin=pin,hits=hits),patch.multiple(matrix,ROOT=ROOT,pin=pin):
        def check():
            protection(monitor.check)
        if args.mode in ("select","formulate"):
            excluded,history=unused(check)
            with patch.object(paired,"original",lambda:list(history)):
                if args.mode=="select":
                    items,access,scope=shelf(check)
                    keep=[v for v in items if v["work"] not in excluded]
                    valid(len({v["work"] for v in keep})==33,"sample")
                    with patch.object(paired,"shelf",lambda _:(keep,access,scope)):
                        return paired.select(check)
                plan=paired.locked("plan.json",args.pin)
                valid(plan["code"]==pin(check),"changed plans")
                return paired.formulate(check,plan)
        data=paired.locked("seal.json",args.pin)
        valid(data["code"]==pin(check),"changed study")
        if args.mode=="retrieve":
            return retrieve(check,monitor,data,args.pin)
        return scoring.score(check,data,args.pin,args.results)


if __name__=="__main__":
    driver.safe(run)

"""Independent pages for the two-field retrieval trial. No prior labels, ranks or search outcomes."""
from pathlib import Path
import sys
from unittest.mock import patch

import d2_title_sample as prior
from d2_title_sample import valid,sha,locked,key,canonical,BASE,ST,desk,guarded,safe
from d2_pool_trace import STUDIES
from d2_terms_sample import FOLDER as FOUR
from d2_title_trace import SCORES

FOLDER=BASE/"separate-cue-1"
old_signature=prior.signature
old_history=prior.history


def signature():
    return key(["separate-1",old_signature(),sha(Path(__file__)),sha(ST/"api/catalog/services/retrieval/edition_question.py"),
                sha(ST/"evals/weknora/d2_hint_run.py"),SCORES])


def previous():
    plans=[]
    for name,sig in STUDIES.items():
        path=BASE/name
        seal=locked(path/"seal.json",locked(path/"scores.json",sig)["seal"])
        plans.append((path,seal))
    plans.append((FOUR,locked(FOUR/"questions.lock.json",prior.LOCK)))
    path=BASE/"titles-1"
    scores=locked(path/"scores.json",SCORES)
    sealed=locked(path/"live.json",scores["live"])
    plans.append((path,locked(path/"seal-v2.json",sealed["seal"])))
    return plans


def history():
    _,qs=old_history()
    # Reuse works but never a previously selected page. All 57 works have now served as sources.
    path,seal=previous()[-1]
    qs.extend(canonical(q) for q in locked(path/"queries.json",seal["questions"]).values())
    valid(len(qs)==251,"history")
    return set(),qs


def task(check,store):
    import blind_review
    with patch.multiple(prior,FOLDER=FOLDER,signature=signature,history=history):
        if len(sys.argv)>1:
            return prior.questions(check,store,sys.argv[1])
        avoid=list(blind_review.load_queue())
        for path,stamp in previous():
            plan=locked(path/"plan.json",stamp["plan"])
            for row in locked(path/"origins.json",plan["answers"]).values():
                line=row["line"]
                for s in line["segments"]:
                    n=s["page_number"]
                    avoid.append((None,dict(edition=line["edition"],segments=[(i,0,0) for i in (n-1,n,n+1)])))
        with patch.object(blind_review,"load_queue",lambda:avoid):
            prior.select(check,store)


if __name__=="__main__":
    FOLDER.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(FOLDER)
    safe(lambda:guarded("hint-sample",task))

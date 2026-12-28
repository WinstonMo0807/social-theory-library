"""Replay the frozen four arms and D2. Reserve a separate full-service test using the same query vectors.
Only query text is available to retrieval. No feedback from a previous question changes the next one.
"""
from pathlib import Path
from contextlib import nullcontext
import sys
from unittest.mock import patch

from d2_title_sample import FOLDER, signature, MODEL
from d2_dense import locked
from d2_unseen import BASE, ST, SHA, key, freeze, sha, valid, desk, TrialGuard, protection
import d2_third as third
import d2_unseen_matrix as matrix
from d2_prefix import safe
import d2_compare


def fingerprint(check):
    return key([third.pin(check),signature(),sha(Path(__file__)),SHA,MODEL,
                sha(ST/"evals/weknora/d2_title_live.py"),sha(ST/"evals/weknora/d2_title_score.py"),
                sha(ST/"api/catalog/services/retrieval/edition_search.py"),
                sha(ST/"evals/weknora/d2_shelf_checks.py")])


def vector_key(stamp,qid):
    return key(["titles-vector-1",stamp,qid])


def run():
    desk.verify_directory(FOLDER)
    with TrialGuard(FOLDER,"title-matrix") as monitor:
        def check():
            protection(monitor.check)
        lock=locked(FOLDER/"questions.lock.json",sys.argv[1])
        _,generation,items,statuses,current=third.driver.context(check)
        from theory_jobs import Archive
        import theory_matrix
        from catalog.services import discovery_projection as dp
        from edition_probe import vectors
        with Archive(BASE/"artifacts") as store:
            nodes,coverage=d2_compare.candidates(items,statuses,MODEL,store,check,current)
            data=dict(code=fingerprint(check),lock=sys.argv[1],questions=lock["questions"],plan=lock["plan"],
                      pairs=lock["pairs"],generation=str(generation.pk),index=dp.verify_generation_index(generation),
                      coverage=freeze(FOLDER/"coverage.json",coverage))
            seal=freeze(FOLDER/"seal-v2.json",data)
            print("seal",seal,"deep units",len(nodes),flush=True)
            original=theory_matrix.trial
            def trial(query,g,books,access,request,guard,graph,vector,reverse):
                valid(books==items and g==generation and statuses==access,"scope")
                row=original(query,g,books,access,request,guard,graph,vector,reverse)
                d2_compare.treatment(row,query,nodes,books)
                row["deep"]=row["arms"].pop("D2")
                return row
            def shared(probes,g,guard):
                valid(len(probes)==1 and generation==g,"vector batch")
                qid,q=probes[0]
                valid(key(["trial-2",q])==qid,"input")
                def infer():
                    vs,tokens=vectors(probes,g,guard)
                    return dict(vector=vs[qid],tokens=tokens)
                result=store.step("title-query-vector",vector_key(seal,qid),infer,current)
                return {qid:result["vector"]},result["tokens"]
            def reuse(root):
                if Path(root).resolve()==d2_compare.OLD/"artifacts":
                    return Archive(root)
                valid(Path(root)==store.root,"archive")
                return nullcontext(store)
            with patch("theory_jobs.Archive",reuse), \
                    patch.multiple(matrix,ROOT=FOLDER,pin=fingerprint,locked=lambda name,sig:locked(FOLDER/name,sig)), \
                    patch.object(theory_matrix,"trial",trial),patch("edition_probe.vectors",shared):
                third.retrieve(check,monitor,data,seal)


if __name__=="__main__":
    safe(run)

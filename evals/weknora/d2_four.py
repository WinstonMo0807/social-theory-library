"""Frozen A-D results before full D2 reading. No grading by the retrieval algorithm."""
from collections import Counter, defaultdict
import json
from math import ceil
import os
from statistics import median

from d2_compare import STUDY, SHA, fingerprint as code_fingerprint, sha
from d2_exam import MIX, freeze, fingerprint
from d2_assess import require
from d2_inventory import read_locked
from d2_work import shelf, BASE, desk, TrialGuard

ARMS = ("A","B","C","D")
STAMP = "921c260a3807afd964f38bc8b4fec7fa1c460ec8a8c6f56653f884e967157e34"


def summary(observations):
    seq=sorted(observations)
    return dict(n=len(seq),p50=median(seq),p95=seq[ceil(.95*len(seq))-1]) if seq else dict(n=0)


def blind(record, seal):
    """One shuffled queue per question, without system, score, hypothesis or quote."""
    require(set(record["arms"])==set(ARMS))
    q=record["key"]
    pool={}
    for branch in record["arms"].values():
        require(len(branch)<=20 and len(set(branch))==len(branch))
        for doc in branch:
            r=record["refs"][doc]
            require(pool.setdefault(r["anchor"],r)==r)
    candidates=[dict(id=fingerprint([seal,q,a]),anchor=a,edition=r["edition"],revision=r["revision"],
        segments=[[s["page_number"],s["start"],s["end"]] for s in r["segments"]],
        relevance_grade=None,page_checked=None,quote_checked=None,attribution_checked=None,
        conditions_checked=None,review_seconds=None,role=None,source=None,adjudicated=False)
        for a,r in pool.items()]
    return dict(question=q,assessment=fingerprint([seal,q]),answerable=None,
                candidates=sorted(candidates,key=lambda c:c["id"]))


def book_ranks(record, works, target):
    """Exploratory bibliography control, never used as a relevance judgment."""
    wanted=set(target["catalogue_hypotheses"])
    require((not wanted)==(target["category"]=="缺证核查") and wanted<=set(works.values()))
    if not wanted:
        return {}
    result={}
    for arm in ARMS:
        hits=[works[record["refs"][k]["edition"]] for k in record["arms"][arm]]
        positions=[hits.index(key)+1 if key in hits else 21 for key in wanted]
        result[arm]=dict(first=min(positions),all=max(positions))
    return result


def trace_works(record, works, target):
    """Where was a *hypothesized work* last seen? This does not label its passages."""
    ids=record["ids"]
    stages={
        "A":(ids["s_sparse"]+ids["s_dense"]+ids["s_contextual"],ids["S_pool"]),
        "C":(ids["patched"]+ids["dense"],ids["W_pool"]),
        # D can nominate excerpts absent from C. This stage measures admission, not raw recall.
        "D":(ids["W_pool"]+record["entered"],ids["D_pool"]),
    }
    def observed(branch):
        return {works[record["refs"][key]["edition"]] for key in branch}
    output={}
    for arm,(before,pool) in stages.items():
        start,admitted,top=map(observed,(before,pool,record["arms"][arm]))
        result=Counter()
        for w in set(target["catalogue_hypotheses"]):
            if w in top:
                result["top20"]+=1
                if w not in admitted:
                    result["top20_outside_rerank"]+=1
            elif w in admitted:
                result["pool_only"]+=1
            elif w in start:
                result["before_pool_only"]+=1
            else:
                result["absent"]+=1
        output[arm]=result
    return output


def aggregate(results):
    output={}
    for bucket,rows in results.items():
        output[bucket]=dict(n=len(rows))
        for arm in ARMS:
            output[bucket][arm]={kind:{str(k):sum(r[arm][kind]<=k for r in rows)
                                   for k in (1,3,5,10,20)} for kind in ("first","all")}
        for left,right in (("A","B"),("C","B"),("C","A"),("D","C")):
            output[bucket][left+"_"+right]={kind:dict(Counter(
                "earlier" if r[left][kind]<r[right][kind] else
                "later" if r[left][kind]>r[right][kind] else "same" for r in rows))
                for kind in ("first","all")}
    return output


def run(check):
    items,access,scope=shelf(check)
    from readonly import g
    from theory_jobs import Archive
    from theory_review import bind_results
    from catalog.services.academic_reading import digest
    study=read_locked("study-v1.json",STUDY)
    matrix=read_locked("matrix-v1.json",STAMP)
    require(matrix["study"]==STUDY and study["scope"]==SHA and matrix["code"]==code_fingerprint(check))
    questions=read_locked("questions-v1.json",study["questions"])
    keys=[digest(["trial",STAMP,k]) for k in questions]
    require(len(keys)==len(set(keys))==40)
    complete=sha(BASE/"matrix-v1-complete.json")
    require(read_locked("matrix-v1-complete.json",complete)==dict(seal=STAMP,keys=keys))
    works={item["edition"]:item["work"] for item in items}
    require(len(works)==58)
    queue=[]
    latency=defaultdict(list)
    counts,warnings=Counter(),Counter()
    stable=[]
    with Archive(BASE/"artifacts") as archive:
        for q,k in zip(questions,keys,strict=True):
            scope()
            row=archive.get(k)
            require(row and row["seal"]==STAMP and row["key"]==q)
            stable.append(fingerprint(row))
            texts=bind_results(g,items,access,row,check)
            card=blind(row,STAMP)
            # Preserve hidden source checks without materializing any body or ranking.
            by_anchor={v["anchor"]:v for v in row["refs"].values()}
            stamps={v["edition"]:v["revision"] for v in items}
            for candidate in card["candidates"]:
                ref=by_anchor[candidate["anchor"]]
                candidate.update(asset=ref["asset"],checksum=ref["checksum"],
                                 source_revision=stamps[ref["edition"]],
                                 segment_hashes=[s["content_hash"] for s in ref["segments"]])
            queue.append(card)
            counts.update(question_anchor_pairs=len(card["candidates"]),
                          documents_checked=len(texts),embedding_tokens=row["tokens"],
                          changed_order=row["arms"]["D"]!=row["arms"]["C"],
                          displaced_top=bool(row["arms"]["C"]) and row["arms"]["C"][0] not in row["ids"]["D_pool"],
                          cross_page=sum(len(r["segments"])>1 for r in card["candidates"]))
            for arm,branch in row["arms"].items():
                counts["slots_"+arm]+=len(branch)
            for label,values in row["warnings"].items():
                for v in values:
                    warnings[label+"_"+v]+=1
            for label,t in dict(row["times"],embedding=row["embedding_ms"]).items():
                if type(t) in (float,int) and label!="repository_us":
                    latency[label].append(t)
        scope()
        # Adjudication may start after A-D without pretending that D2 has run.
        review=freeze(BASE/"masked-four-v1.json",sorted(queue,key=lambda r:r["assessment"]))
        targets=read_locked("review-v1.json",study["review"])
        require(set(targets)==set(questions) and Counter(r["category"] for r in targets.values())==MIX)
        groups=defaultdict(list)
        stages=defaultdict(Counter)
        for i,q in enumerate(questions):
            check()
            row=archive.get(keys[i])
            require(fingerprint(row)==stable[i])
            target=targets[q]
            require(target["human_grades"] is None and target["status"]=="unjudged")
            ranks=book_ranks(row,works,target)
            if ranks:
                for arm,counts_at_stage in trace_works(row,works,target).items():
                    stages[arm].update(counts_at_stage)
                groups["all"].append(ranks)
                groups[target["category"]].append(ranks)
                if len(set(target["catalogue_hypotheses"]))>1:
                    groups["multi"].append(ranks)
        scope()
    require(len(groups["all"])==38 and code_fingerprint(check)==matrix["code"])
    report=dict(study=STUDY,seal=STAMP,completed=complete,masked=review,
                identities=stable,work_stages=stages,work_control=aggregate(groups),counts=counts,warnings=warnings,
                latency_ms={k:summary(v) for k,v in latency.items()},human_grades=0,
                relevance=None,negative_controls_ungraded=2,scope=SHA)
    receipt=freeze(BASE/"four-results-v1.json",report)
    print(json.dumps(dict(receipt=receipt,counts=counts,work_control=report["work_control"]["all"],
                          latency=report["latency_ms"],warnings=warnings)))


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-four-results") as guard:
        run(guard.check)

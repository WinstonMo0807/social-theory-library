"""Separate masked grading, human disagreement, negative controls and adjudication.

No answer key, access token, source bodies, rank, or retrieval arm in a review row.
Use review_queue.resolve_for_review to reopen a selected item with the viewer's ACL.
"""
from math import isfinite
import os

from d2_exam import fingerprint, freeze
from d2_compare import BASE, STUDY, read_locked, sha, desk, TrialGuard

FIELDS=("page_checked","quote_checked","attribution_checked","conditions_checked")
ARMS=("A","B","C","D","D2")


def require(value):
    if not value:
        raise ValueError("incomplete or inconsistent assessment")


def masked(record,seal):
    question=record["key"]
    refs=record["refs"]
    pool={}
    require(set(record["arms"])==set(ARMS))
    for branch in record["arms"].values():
        require(len(branch)<=20 and len(branch)==len(set(branch)))
        for k in branch:
            row=refs[k]
            anchor=row["anchor"]
            require(row==pool.setdefault(anchor,row))
    rows=[]
    for k,v in pool.items():
        rows.append(dict(id=fingerprint([seal,question,k]),anchor=k,edition=v["edition"],revision=v["revision"],
            segments=[[s["page_number"],s["start"],s["end"]] for s in v["segments"]],
            relevance_grade=None,page_checked=None,quote_checked=None,attribution_checked=None,
            conditions_checked=None,review_seconds=None,role=None,source=None,adjudicated=False))
    return dict(question=question,assessment=fingerprint([seal,question]),answerable=None,
                candidates=sorted(rows,key=lambda r:r["id"]))


def score(record,seal,decision):
    from review_queue import graded_scores
    template=masked(record,seal)
    require(decision["question"]==record["key"] and decision["assessment"]==template["assessment"])
    require(decision.get("source")=="human" and decision.get("adjudicated") is True and
            type(decision["answerable"]) is bool)
    by_id={v["id"]:v for v in decision["candidates"]}
    require(len(by_id)==len(decision["candidates"])==len(template["candidates"]))
    grades={}
    for item in template["candidates"]:
        require(item["id"] in by_id)
        row=by_id[item["id"]]
        require(all(item[k]==row[k] for k in ("id","anchor","edition","revision","segments")))
        require(row["source"]=="human" and row["adjudicated"] is True and
                type(row["relevance_grade"]) is int and row["relevance_grade"] in range(4))
        require(all(type(row[k]) is bool for k in FIELDS))
        require(type(row["review_seconds"]) in (float,int) and isfinite(row["review_seconds"])
                and row["review_seconds"]>0 and row["role"] in
                ("direct","counter","qualifies","context","unrelated"))
        require(row["relevance_grade"]<3 or (row["role"]=="direct" and all(row[k] for k in FIELDS)))
        grades[row["anchor"]]=row
    result={}
    for arm,ids in record["arms"].items():
        ranking=list(dict.fromkeys(record["refs"][doc]["anchor"] for doc in ids))
        # An answerable question with no judged positives is unresolved, not zero recall.
        if not decision["answerable"]:
            require(not any(v["relevance_grade"]==3 for v in grades.values()))
            metrics=dict(status="negative_control",false_claim=None)
        elif not any(v["relevance_grade"]>=2 for v in grades.values()):
            metrics=dict(status="no_positive_in_pool")
        elif not all(v["page_checked"] and v["quote_checked"] for v in grades.values()):
            metrics=dict(status="failed_evidence_check")
        else:
            metrics=dict(status="graded",**graded_scores(ranking,grades))
        result[arm]=dict(metrics,checked=len(ranking),
                         matches={f:sum(grades[k][f] for k in ranking) for f in FIELDS},
                         counter_or_limits=sum(grades[k]["role"] in {"counter","qualifies"} for k in ranking))
    return dict(arms=result,pooled=len(grades),seconds=sum(row["review_seconds"] for row in grades.values()))


def prepare(check):
    from d2_work import shelf
    items,access,scope=shelf(check)
    from theory_jobs import Archive
    from theory_review import bind_results
    from readonly import g
    plan=read_locked("study-v1.json",STUDY)
    questions=read_locked("questions-v1.json",plan["questions"])
    stamp=sha(BASE/"matrix-v1.json")
    seal=sha(BASE/"matrix-v1-d2.json")
    require(read_locked("matrix-v1-d2.json",seal)["base"]==stamp)
    payload=[]
    with Archive(BASE/"artifacts") as store:
        for key in questions:
            scope()
            primary=fingerprint(["trial",stamp,key])
            extended=fingerprint(["augment",seal,primary])
            row=store.get(primary)
            extra=store.get(extended)
            require(row and extra and row["seal"]==stamp and extra["seal"]==seal and
                    row["key"]==extra["key"]==key and extra["base"]==primary)
            row["arms"]["D2"]=extra["ranking"]
            bind_results(g,items,access,row,check)
            payload.append(masked(row,seal))
        scope()
        require(len(payload)==40)
        return freeze(BASE/"masked-v1.json",sorted(payload,key=lambda x:x["assessment"]))


if __name__=="__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-ungraded-review") as guard:
        print(prepare(guard.check))

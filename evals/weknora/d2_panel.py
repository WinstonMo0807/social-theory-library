"""Adjudicate the four completed arms only. No automatic votes, titles or invented fifth arm."""
import argparse
from collections import Counter
from math import isfinite
from statistics import mean
import json
import os
import re

from d2_assess import require,FIELDS
from d2_exam import fingerprint,freeze
from d2_four import ARMS,STAMP,blind
from d2_inventory import read_locked,SHA
from d2_work import shelf,BASE,desk,TrialGuard

POOL="31343da495422ba6b48d747c1bdb72f309772ea642fb37885b2cb5f6dc88d1d8"
REPORT="6b8b8dcedea432b3c6e041b83b046162f17c83cdb6eb674c067a26c4cd18198c"
SCORES=("recall_at_20","precision_at_5","ndcg_at_10","mrr","top3_direct")


def evaluate(record,template,decision,*,seal=STAMP,mask=blind):
    from review_queue import graded_scores
    require(record["seal"]==seal and template["question"]==record["key"] and
            set(decision)==set(template)|{"source","adjudicated"} and
            decision["assessment"]==template["assessment"] and decision["question"]==record["key"])
    require(decision["source"]=="human" and decision["adjudicated"] is True and
            type(decision["answerable"]) is bool)
    expected=mask(record,seal)
    require(expected["assessment"]==template["assessment"])
    submitted={v["id"]:v for v in decision["candidates"]}
    require(len(submitted)==len(decision["candidates"])==len(template["candidates"])==
            len(expected["candidates"]))
    edits={"role","relevance_grade","source","adjudicated","review_seconds",*FIELDS}
    grades={}
    for row,frozen in zip(template["candidates"],expected["candidates"],strict=True):
        require(all(row[k]==v for k,v in frozen.items()) and row["id"] in submitted)
        vote=submitted[row["id"]]
        require(set(row)==set(vote) and all(vote[k]==row[k] for k in row.keys()-edits))
        grade=vote["relevance_grade"]
        seconds=vote["review_seconds"]
        require(vote["source"]=="human" and vote["adjudicated"] is True and
                type(grade) is int and grade in range(4) and all(type(vote[k]) is bool for k in FIELDS)
                and type(seconds) in (int,float) and isfinite(seconds) and seconds>0)
        require(vote["role"] in ("direct","counter","qualifies","context","unrelated"))
        require((grade==3)==(vote["role"]=="direct") and (grade!=3 or all(vote[k] for k in FIELDS)))
        require((grade==0)==(vote["role"]=="unrelated"))
        grades[row["anchor"]]=vote
    require(len(grades)==len(submitted))
    if not all(g["quote_checked"] and g["page_checked"] for g in grades.values()):
        status="failed_evidence_check"
    elif not decision["answerable"]:
        require(all(g["relevance_grade"]!=3 for g in grades.values()))
        status="negative_control"
    elif not any(g["relevance_grade"]>=2 for g in grades.values()):
        status="no_positive_in_pool"
    else:
        status="graded"
    arms={}
    for name,ids in record["arms"].items():
        anchors=list(dict.fromkeys(record["refs"][doc]["anchor"] for doc in ids))
        arms[name]=dict(positions=len(anchors),checks={k:sum(grades[a][k] for a in anchors) for k in FIELDS},
                        limits_or_counter=sum(grades[a]["role"] in ("qualifies","counter") for a in anchors),
                        scores=graded_scores(anchors,grades) if status=="graded" else None)
    return dict(status=status,assessment=template["assessment"],arms=arms,answer_false_claim=None,
                seconds=sum(g["review_seconds"] for g in grades.values()))


def aggregate(rows,expected,*,arms=ARMS):
    require(len(set(r["assessment"] for r in rows))==len(rows)<=expected)
    graded=[r for r in rows if r["status"]=="graded"]
    complete=len(rows)==expected and all(r["status"] in ("graded","negative_control") for r in rows)
    return dict(pending=expected-len(rows),states=dict(Counter(r["status"] for r in rows)),
                denominator="adjudicated_pool",positive_questions=len(graded),
                seconds=sum(r["seconds"] for r in rows),
                scores={arm:{k:mean(float(r["arms"][arm]["scores"][k]) for r in graded)
                             for k in SCORES} for arm in arms} if graded and complete else None)


def audit(check,judgments=None):
    items,access,scope=shelf(check)
    from theory_jobs import Archive
    from readonly import g
    from theory_review import bind_results
    from catalog.services.academic_reading import digest
    results=read_locked("four-results-v1.json",REPORT)
    require(results["seal"]==STAMP and results["masked"]==POOL and results["scope"]==SHA)
    masked=read_locked("masked-four-v1.json",POOL)
    templates={row["question"]:row for row in masked}
    require(len(templates)==len(masked)==40)
    votes={}
    if judgments is not None:
        require(re.fullmatch("[0-9a-f]{64}",judgments))
        path=BASE/("human-four-"+judgments+".json")
        require(not path.is_symlink() and path.is_file() and path.stat().st_uid==os.getuid()
                and not path.stat().st_mode & 0o077 and path.stat().st_size<=6_000_000)
        decisions=read_locked(path,judgments)
        votes={v["question"]:v for v in decisions}
        require(0<len(votes)==len(decisions) and votes.keys()<=templates.keys())
    rows=[]
    n=0
    with Archive(BASE/"artifacts") as archive:
        keys=read_locked("matrix-v1-complete.json",results["completed"])
        require(keys["seal"]==STAMP and len(keys["keys"])==len(results["identities"])==len(templates))
        for key,identity in zip(keys["keys"],results["identities"],strict=True):
            check()
            record=archive.get(key)
            require(fingerprint(record)==identity and record["seal"]==STAMP and
                    key==digest(["trial",STAMP,record["key"]]))
            q=record["key"]
            form=templates.pop(q)
            require([v["id"] for v in form["candidates"]]==
                    [v["id"] for v in blind(record,STAMP)["candidates"]])
            n+=len(form["candidates"])
            if q in votes:
                # Re-resolve each submitted question against current source and permissions.
                bind_results(g,items,access,record,check)
                rows.append(evaluate(record,form,votes[q]))
        require(not templates and n==results["counts"]["question_anchor_pairs"])
        scope()
        summary=aggregate(rows,len(masked))
        if votes:
            data=dict(queue=POOL,source=judgments,summary=summary,decisions=rows)
            freeze(BASE/("adjudication-"+fingerprint(data)+".json"),data)
        return dict(summary,questions=len(masked),pairs=n)


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument("--judgments",help="SHA256 of the separately adjudicated private file")
    args=parser.parse_args()
    desk.verify_directory(BASE)
    with TrialGuard(BASE,"d2-panel") as monitor:
        def check():
            monitor.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("operator")
        print(json.dumps(audit(check,args.judgments)))

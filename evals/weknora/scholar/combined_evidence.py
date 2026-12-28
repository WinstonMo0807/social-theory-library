"""Joint evidence for a question, distinct from a work hit or a single direct snippet.

The two requirements are visible in the isolated adjudication folder only
after both batches. A reviewer can nominate multiple coherent sets. Never
manufacture a complete answer by crossing halves of different interpretations.
"""
from argparse import ArgumentParser
from collections import Counter
from math import isfinite
from pathlib import Path
from unittest.mock import patch

from contexts import preflight
from d2_assess import ARMS, FIELDS, masked
from d2_panel import evaluate
from d2_route_panel import votes_for
from scholar import edition_grade as grade, research_inquiry as study
from scholar.boundary_reading import FIVE_PLAN
from scholar.edition_trial import session, key, desk, sha, locked, freeze, valid, StrictProbe


def prompts(source, variants, requirements, questions, cards):
    """Join by original position, not the sorted order of the frozen JSON."""
    indices = {}
    for n, row in enumerate(source.splitlines(),1):
        category,works,text = row.split("\t")
        indices[key(["trial-2",text])] = (n,text)
    valid(len(indices)==40 and set(requirements)==set(range(1,41)), "base_questions")
    matched = set()
    for row in variants.splitlines():
        pos,text = row.split("\t")
        index = int(pos)
        valid(index in study.prior.first.VERSIONS and index not in matched,"unknown_parent")
        matched.add(index)
        indices[key(["trial-2",text])] = (index,text)
    valid(len(indices)==48 and set(indices)==questions.keys()==cards.keys(), "different_questions")
    out = {}
    for qid in sorted(indices):
        n,text = indices[qid]
        valid(questions[qid]==text and cards[qid]["question"]==qid,"changed_prompt")
        conditions = requirements[n]
        # No expected titles, categories, rank, group, position or parent ids.
        out[qid] = dict(question=qid,parts=conditions,
                        assessment=key([qid,cards[qid]["assessment"],conditions]))
    return out


def judge(record, card, decision, need, link, stamp, works, *, require_pair=False):
    """Reuse the original human decision and add only a link between existing evidence IDs."""
    base = evaluate(record,card,decision,seal=stamp,mask=masked)
    valid(set(link)=={"question","assessment","source","adjudicated","sets","seconds"} and
          record["key"]==link["question"]==need["question"] and link["assessment"]==need["assessment"]
          and link["source"]=="human" and link["adjudicated"] is True and
          type(link["seconds"]) in (int,float) and isfinite(link["seconds"]) and
          0<link["seconds"]<86400 and type(link["sets"]) is list,"incomplete_links")
    reviewed = {v["id"]:v for v in decision["candidates"]}
    valid(len(reviewed)==len(decision["candidates"]), "duplicate_candidate")
    valid(not link["sets"] or base["status"]=="graded","unsupported_answer")
    groups = set()
    for pair in link["sets"]:
        valid(type(pair) is list and len(pair)==2,"missing_requirement")
        sides = []
        for ids in pair:
            valid(type(ids) is list and ids and all(isinstance(x,str) for x in ids) and
                  len(ids)==len(set(ids)) and set(ids) <= reviewed.keys(),"unbound_requirement")
            for uid in ids:
                row = reviewed[uid]
                valid(row["relevance_grade"]>=2 and row["role"] in ("direct","counter","qualifies")
                      and all(row[k] is True for k in FIELDS),"unverified_support")
            sides.append(frozenset(ids))
        if require_pair:
            left,right = ({works[reviewed[uid]["edition"]] for uid in side} for side in sides)
            valid(len(left|right)>=2,"one_work_for_comparison")
        valid(tuple(sides) not in groups,"duplicate_combination")
        groups.add(tuple(sides))
    if not groups:
        return dict(status=("no_complete_set" if base["status"]=="graded" else base["status"]),
                    seconds=link["seconds"],arms=None)
    by_anchor = {row["anchor"]:uid for uid,row in reviewed.items()}
    ranks = {}
    for arm, docs in record["arms"].items():
        found = {}
        for pos, doc in enumerate(docs[:20],1):
            uid = by_anchor[record["refs"][doc]["anchor"]]
            found.setdefault(uid,pos)
        # The last necessary original in the first complete set determines its rank.
        at = min((max(found[i] for i in a|b) for a,b in groups if (a|b)<=found.keys()),default=None)
        ranks[arm] = at
    return dict(status="adjudicated_set",arms=ranks,seconds=link["seconds"])


def summarize(rows):
    groups = Counter(v["status"] for v in rows)
    ranked = [v for v in rows if v["arms"] is not None]
    return dict(status=dict(groups),denominator=len(ranked),
                extra_seconds=sum(v["seconds"] for v in rows),
                counts=({arm:{str(n):sum(r["arms"][arm] is not None and r["arms"][arm]<=n
                                          for r in ranked) for n in (3,5,10,20)}
                         for arm in ARMS} if ranked else None))


def run(check, store, args):
    root=study.ROOT
    desk.verify_directory(root)
    summary = locked(root/"exposure.json",args.exposure)
    valid(summary["plan"]==FIVE_PLAN and len(set(summary["results"]))==len(summary["results"])==2,
          "not_both_shards")
    with patch.multiple(grade,ROOT=root,EXPOSURE=args.exposure),patch.object(grade.review,"ROOT",root),\
            patch.object(grade.trial,"ROOT",root):
        report,plan,pool,records,_,_,_,items,_,current,_,_ = grade.reopen(check,store)
    valid(summary==report and plan["protocol"]==study.RULE and len(records)==48,"wrong_protocol")
    with patch.multiple(study.prior.paired,SOURCE=study.SOURCE,INPUTS=study.INPUTS):
        conditions = prompts(*study.prior.paired.read_inputs(),study.checked_criteria(),
                             pool["questions"],pool["cards"])
    code=sha(Path(__file__))
    current()
    packet = freeze(root/"requirements-review.json",dict(review=summary["review"],
                    protocol=code,questions=conditions))
    if args.links is None:
        print("requirements",packet,len(conditions),"ungraded")
        return
    primary = votes_for(root,args.primary,summary["review"],pool["cards"])
    links = votes_for(root,args.links,packet,conditions)
    valid(primary.keys()==links.keys()==records.keys(),"partial_panel")
    labels = locked(root/"hypotheses.json",plan["labels"])
    works = {item["edition"]:item["work"] for item in items}
    rows = {}
    for qid,record in records.items():
        check()
        # The number of required works defines comparison tasks. Their predicted
        # identities must not determine which works count for the human judgment.
        rows[qid] = judge(record,pool["cards"][qid],primary[qid],conditions[qid],links[qid],
                          pool["stamp"],works,require_pair=len(labels[qid]["catalogue_hypotheses"])==2)
    groups = {}
    for name,n in (("main",38),("variants",8),("negative",2)):
        batch = [rows[q] for q,v in labels.items() if
                 ("variants" if v["parent"] else "main" if v["catalogue_hypotheses"] else "negative")==name]
        valid(len(batch)==n,"mixed_questions")
        groups[name]=summarize(batch)
    data=dict(packet=packet,primary=args.primary,links=args.links,outcomes=rows,groups=groups,
              publication=False,scope="pooled_originals_only")
    current()
    valid(code==sha(Path(__file__)),"changed_measure")
    result=key(data)
    store.put(result,data)
    valid(store.get(result)==data,"missing_score_receipt")
    print("linked-sets",result,groups["main"]["denominator"])


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("exposure")
    cli.add_argument("--primary")
    cli.add_argument("--links")
    args=cli.parse_args()
    if bool(args.primary)!=bool(args.links):
        cli.error("Both adjudicated packets are required for scoring.")
    preflight.main(False)
    with patch.multiple(session,Probe=StrictProbe,TrialGuard=study.StudyGuard):
        session.safe(lambda:session.protected("joint-evidence",False,lambda check,store:run(check,store,args)))

"""Bind a separately adjudicated human packet to one masked, paired trial.

Read only the explicitly supplied private packet. Never collect individuals'
Mac notes, infer judgments from clicks or count a paired prompt as two people.
"""
from argparse import ArgumentParser
from pathlib import Path
from unittest.mock import patch
import os
import re

import d2_four
import d2_panel
from d2_paired_queue import card
from d2_route_questions import (ROOT, KINDS, PROTOCOL, locked, sha, key, valid, desk,
                                guarded, safe, freeze)
from d2_route_losses import METRICS
from d2_work import shelf


ARMS = tuple(PROTOCOL["arms"])


def votes_for(folder, packet, masked, templates):
    if packet is None:
        return {}
    valid(re.fullmatch("[a-f0-9]{64}",packet),"bad_digest")
    path = folder/("adjudicated-"+packet+".json")
    valid(not path.is_symlink() and path.is_file() and path.stat().st_uid==os.getuid()
          and not path.stat().st_mode & 0o077 and path.stat().st_size<=6_000_000,"private_file")
    data = locked(path,packet)
    valid(set(data)=={"review","decisions"} and data["review"]==masked and
          type(data["decisions"]) is list,"wrong_packet")
    votes={v["question"]:v for v in data["decisions"]}
    valid(0<len(votes)==len(data["decisions"]) and votes.keys()<=templates.keys(),"mixed")
    return votes


def judge(row, template, decision, stamp, scope):
    record = dict(row,key=row["query"],arms=dict(row["arms"],D2=row["deep"],D3=row["route"]["top"]))
    valid(set(record["arms"])==set(ARMS),"arms")
    def rebuild(article, _):
        with patch.object(d2_four,"ARMS",ARMS):
            return card(article,article["key"],stamp,scope)
    valid(template==rebuild(record,row["seal"]),"changed_mask")
    if decision is None:
        return None
    return d2_panel.evaluate(record,template,decision,seal=row["seal"],mask=rebuild)


def audit(check,store,kind,packet):
    from readonly import g
    from matched_shelf import verified
    from catalog.services.discovery_projection import verify_generation_index
    desk.verify_directory(ROOT)
    folder=ROOT/kind
    desk.verify_directory(folder)
    scores=locked(folder/"metrics.json",METRICS[kind])
    raw=locked(folder/"results.json",scores["results"])
    seal=locked(folder/"seal.json",scores["seal"])
    review=locked(folder/"review.json",scores["blind"])
    templates={v["question"]:v for v in review["items"]}
    items,access,current=shelf(check)
    books={b["edition"]:b for b in items}
    scope={ed:b["revision"] for ed,b in books.items()}
    def stable():
        current()
        valid(seal["generation"]==str(g.pk) and seal["index"]==verify_generation_index(g),"index")
    stable()
    valid(seal["kind"]==kind and raw["seal"]==scores["seal"] and len(scope)==58
          and scope==review["scope"] and len(templates)==len(review["items"])==24
          and review["prompts"]==locked(folder/"queries.json",seal["questions"])
          and raw["entries"].keys()==templates.keys()==review["prompts"].keys(),"drift")
    votes=votes_for(folder,packet,scores["blind"],templates)
    rows=[]
    checked=0
    for qid,(handle,stamp) in raw["entries"].items():
        check()
        row=store.get(handle)
        valid(row["query"]==qid and key(row)==stamp and row["seal"]==scores["seal"],"changed")
        docs=list(dict.fromkeys(k for group in (*row["arms"].values(),row["deep"],row["route"]["top"])
                                for k in group))
        refs=verified(g,docs,access,books,check)
        valid(all(refs[k]==row["refs"][k] for k in docs),"changed_page")
        checked+=len(templates[qid]["candidates"])
        result=judge(row,templates[qid],votes.get(qid),scores["results"],scope)
        if result is not None:
            rows.append(result)
    stable()
    valid(checked==scores["pool"],"mask_total")
    summary=d2_panel.aggregate(rows,len(templates),arms=ARMS)
    report=dict(kind=kind,positions=checked,masked=scores["blind"],packet=packet,
                code=sha(Path(__file__)),panel=sha(Path(d2_panel.__file__)),summary=summary)
    print(kind,checked,summary,flush=True)
    print("receipt",freeze(folder/("panel-"+key(report)+".json"),report))


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("kind",choices=KINDS)
    cli.add_argument("--adjudicated")
    args=cli.parse_args()
    safe(lambda:guarded("route-panel",lambda check,store:audit(check,store,args.kind,args.adjudicated)))

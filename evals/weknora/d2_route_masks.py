"""Seal both anonymous reading queues before either paired study is scored."""
from argparse import ArgumentParser
from unittest.mock import patch

from d2_route_score import d2_four, card
from d2_route_questions import ROOT, KINDS, PROTOCOL, valid, locked, freeze, key, safe, guarded, desk
from d2_route_resume import CHAPTER, validate
from d2_work import shelf


def mask(check, store, control):
    validate(check, store, complete=True)
    items, _, current = shelf(check)
    scope = {v["edition"]:v["revision"] for v in items}
    valid(len(scope)==58, "wrong_scope")
    records = []
    for k, stamp in zip(KINDS, (CHAPTER,control), strict=True):
        folder=ROOT/k
        desk.verify_directory(folder)
        raw=locked(folder/"results.json",stamp)
        seal=locked(folder/"seal.json",raw["seal"])
        prompts=locked(folder/"queries.json",seal["questions"])
        valid(len(prompts)==24 and seal["kind"]==k and raw["entries"].keys()==prompts.keys(),"partial")
        records.append((folder,stamp,raw,prompts))
    for folder,stamp,raw,prompts in records:
        current()
        cards=[]
        with patch.object(d2_four,"ARMS",tuple(PROTOCOL["arms"])):
            for qid,(handle,digest) in raw["entries"].items():
                check()
                row=store.get(handle)
                valid(row["seal"]==raw["seal"] and row["query"]==qid and key(row)==digest,"drift")
                arms=dict(row["arms"],D2=row["deep"],D3=row["route"]["top"])
                cards.append(card(dict(row,arms=arms),qid,stamp,scope))
        ids=[c["id"] for v in cards for c in v["candidates"]]
        valid(ids and len(set(ids))==len(ids),"duplicate")
        current()
        print(folder.name,len(ids),freeze(folder/"review.json",dict(scope=scope,prompts=prompts,
              items=sorted(cards,key=lambda v:v["assessment"]))),flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("control")
    args=cli.parse_args()
    safe(lambda:guarded("route-mask",lambda check,store:mask(check,store,args.control)))

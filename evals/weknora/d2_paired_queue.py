"""Prepare a separate theory-question reader queue. Exclude every literal control."""
import argparse
from pathlib import Path
import json

from d2_work import BASE, TrialGuard, shelf
from d2_exam import fingerprint as key, canonical, freeze
from d2_compare import sha
from d2_prefix import safe
from d2_unseen import valid, protection
from d2_four import blind


FIRST="b21342f66a47deaf3caa4ff0bb7129a6e7f65be4c881eeacc1dff745d0858f29"


def card(record,qid,stamp,stamps):
    masked=blind(dict(record,key=qid),stamp)
    by_anchor={v["anchor"]:v for v in record["refs"].values()}
    for c in masked["candidates"]:
        ref=by_anchor[c["anchor"]]
        valid(c["edition"]==ref["edition"] and c["revision"]==ref["revision"] and
              c["segments"]==[[s["page_number"],s["start"],s["end"]] for s in ref["segments"]],"source")
        c.update(asset=ref["asset"],checksum=ref["checksum"],source_revision=stamps[c["edition"]],
                 segment_hashes=[s["content_hash"] for s in ref["segments"]])
    return masked


def build(check,second):
    items,access,current=shelf(check)
    from theory_jobs import Archive
    from readonly import g
    from matched_shelf import verified
    allowed={v["edition"]:v for v in items}
    stamps={k:v["revision"] for k,v in allowed.items()}
    queue=[]
    prompts={}
    excluded=set()
    works=set()
    with Archive(BASE/"artifacts") as store:
        for directory,digest in [("paired-source-1",FIRST),("paired-source-2b",second)]:
            def locked(name,sig):
                path=BASE/directory/(name+".json")
                valid(not path.is_symlink() and sha(path)==sig,"receipt")
                return json.loads(path.read_bytes())
            score=locked("scores",digest)
            result=locked("results",score["results"])
            seal=locked("seal",score["seal"])
            pairs=locked("pairs",seal["pairs"])
            queries=locked("queries",seal["questions"])
            origins=locked("origins",locked("plan",seal["plan"])["answers"])
            review=locked("review",score["review"])
            valid(len(pairs)==12 and len(review)==24 and result["seal"]==score["seal"],"study")
            for uid,pair in pairs.items():
                current()
                work=origins[uid]["line"]["work"]
                valid(work not in works,"overlapping source work")
                works.add(work)
                qid=pair["question"]
                excluded.add(pair["quote"])
                valid(key(["trial-2",queries[qid]])==qid and qid not in prompts,"question")
                prompts[qid]=queries[qid]
                handle,signature=result["entries"][qid]
                row=store.get(handle)
                valid(key(row)==signature and row["query"]==qid and row["seal"]==score["seal"],"result")
                valid(blind(dict(row,key=qid),score["results"]) in review,"mask")
                ids=set(d for values in row["arms"].values() for d in values)
                valid(verified(g,ids,access,allowed,check)=={i:row["refs"][i] for i in ids},"stale")
                queue.append(card(row,qid,score["results"],stamps))
    ids=[v["id"] for r in queue for v in r["candidates"]]
    valid(len(works)==len(queue)==len(set(canonical(q) for q in prompts.values()))==24 and
          not excluded.intersection(prompts) and len(ids)==len(set(ids)),"duplicate")
    current()
    payload=dict(scope=stamps,prompts=prompts,items=sorted(queue,key=lambda r:r["assessment"]))
    print("research review",len(prompts),len(ids),freeze(BASE/"paired-review-1.json",payload))


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("scores")
    args=cli.parse_args()
    with TrialGuard(BASE,"paired-review") as monitor:
        build(lambda:protection(monitor.check),args.scores)


if __name__=="__main__":
    safe(main)

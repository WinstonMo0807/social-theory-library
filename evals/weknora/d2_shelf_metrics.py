"""Summarize only successful, nonrepeated uploads. Preserve failed run and partial observations separately."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys

from d2_shelf_online import DONE,checked,read,check,PACKETS,document,FOLDER,safe
from d2_shelf_checks import quantiles
from d2_bound_metrics import measure


def summary(approved,records):
    check(len(approved)==len(records)==57,"incomplete")
    group=Counter()
    durations=[]
    activate=[]
    for n,(a,r) in enumerate(zip(approved,records,strict=True),1):
        check(r["source"]==PACKETS and r["number"]==n and r["document"]==document(a)
              and r["level"]==a["access"] and r["count"]==a["count"] and
              not r["read_only"] and not r["existing"] and r["hits"] in range(1,6)
              and len(r["ms"])+1==len(a["hashes"]) and r["size"]>0,"unexpected_receipt")
        group.update(books=1,rows=r["count"],bytes=r["size"],seconds=r["elapsed"],verified_hits=r["hits"])
        group[r["level"]]+=r["count"]
        durations.extend(r["ms"])
        activate.append(r["commit_ms"])
    check((group["public"],group["registered"])==(43080,106854),"partition")
    return dict(dict(group),seconds=round(group["seconds"],2),windows_s=round(group["rows"]/group["seconds"],2),
                batch_ms=quantiles(durations),activate_ms=quantiles(activate))


def main():
    approved=checked()
    records=[read(DONE/(a["document"]+".json")) for a in approved]
    totals=summary(approved,records)
    print(json.dumps(totals))
    linked={}
    net=0
    for path in sys.argv[1:]:
        folder=FOLDER/path
        check(folder.parent==FOLDER and folder.is_dir() and not folder.is_symlink(),"folder")
        events=[json.loads(s) for s in (folder/"steps.jsonl").read_text().splitlines()]
        info=measure(folder)
        check(info["complete_brackets"] and info["original_restored"] and
              set(info["levels"])<={"1","2"},"partial_session")
        if folder.name.startswith("shelf-import-"):
            finish,=[e for e in events if e["stage"]=="finished"]
            books=[e for e in events if e["stage"]=="book"]
            check(not finish["read_only"] and finish["processed"]==len(books) and
                  finish["old"]==640 and finish["models"]==0,"incomplete")
            for e in books:
                i=e["edition"]
                receipt=read(folder/(str(i)+".json"))
                check(i not in linked and receipt==records[i-1],"repeat")
                linked[i]=receipt
            net+=finish["delta"]
        print(json.dumps(info))
    check(len(linked)==57 and net==totals["bytes"],"meter")
    print("unique",len(linked),"measured tenant bytes",net)


if __name__=="__main__":
    safe(main)

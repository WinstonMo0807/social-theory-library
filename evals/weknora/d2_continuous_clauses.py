"""Independent clause review of all same-sentence conflicts. No publication or query changes."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from d2_continuous import MODEL, FOLDER, guarded, safe, freeze, locked, valid, sha, key, selections, Reader
from d2_continuous_audit import LEDGER
from d2_continuous_notes import SEAL, relabel

AUDIT = "76252f8e5bbe31338e0c246a874b45760d30cb3d23bdcb3209a2535db80f7ceb"


def run(check,store,batches):
    from catalog.services.retrieval import continuous_clauses as cc
    report = locked(FOLDER/"audit.json",AUDIT)
    ledger = locked(FOLDER/"ledger.json",LEDGER)
    roles = locked(FOLDER/"roles.json",ledger["replies"])
    summary = locked(FOLDER/"focus.json",report["focus"])
    valid(report["ledger"]==LEDGER and summary["roles"]==ledger["replies"] and
          summary["protocol"]==sha(Path(cc.focus.__file__)) and summary["bind"]==sha(Path(cc.cn.__file__)),
          "protocol")
    stats, grades, risks = Counter(), Counter(), Counter()
    reader = Reader(check,store,batches)
    receipts = {}
    try:
        for n,book,_,run,rows,groups,_,current,cr in selections(check,store,SEAL):
            current()
            labels,handles = relabel(book,rows,groups,cr,roles["replies"],store.get)
            record = summary["books"][str(n)]
            valid(record["roles"]==handles,"labels")
            for a,b,k,stamp,result in record["entries"]:
                check()
                initial = store.get(k)
                valid(key(initial)==stamp,"changed_outline")
                held = cc.focus.bind(book,run,rows,a,b,MODEL,labels,initial)
                valid(key(held)==result,"changed_draft")
                if held["holds"] != [[0,"multiple_roles_need_clauses"]]:
                    continue
                handle,prompt,body,shape,limit = cc.request(book,rows,a,b,MODEL,initial)
                value = reader.ask("continuous-clauses",handle,prompt,body,shape,current,limit)
                if value is None:
                    print("deferred",len(receipts),flush=True)
                    return
                result = cc.bind(book,run,rows,a,b,MODEL,labels,initial,value)
                valid(k not in receipts and result["state"]=="held" and not result["retrieval_eligible"],"promotion")
                receipts[k] = [handle,key(value),key(result)]
                grades[result["coverage"]] += 1
                risks.update(result["flags"])
                stats.update(packets=1, clauses=len(body["原文"]), selected=len(result["selected"]),
                             same_sentence=int(result["same_sentence"]),no_flags=int(not result["flags"]),
                             cross=sum(len(v["ref"]["segments"])>1 for v in result["selected"]))
                stats.update(x["role"] for x in result["selected"])
            current()
            print("checked",n,dict(stats),flush=True)
    finally:
        reader.finish()
    current()
    valid(len(receipts)==report["holds"]["multiple_roles_need_clauses"],"incomplete")
    data = dict(audit=AUDIT, model=MODEL, state="held",protocol=sha(Path(cc.__file__)),
                entries=receipts,counts=dict(stats),grades=dict(grades),flags=dict(risks))
    print("clauses",freeze(FOLDER/"clauses.json",data),dict(grades),dict(risks),flush=True)


if __name__=="__main__":
    p = ArgumentParser()
    p.add_argument("--batches",type=int,choices=range(5),default=0)
    args = p.parse_args()
    safe(lambda:guarded("continuous-clauses",lambda check,store:run(check,store,args.batches)))

"""Paired, alternating-order orphan checks over the same unopened volumes. No model calls."""
from argparse import ArgumentParser, Namespace
from pathlib import Path
import resource
from time import monotonic

from books import compile_book, first_packets, shelf_step
from contexts.session import protected,safe,swap_mib
from d2_discourse_plan import key,sha,valid
from d2_scholar_trial import limited


def run(check,store,plan_id,count):
    fetch = compile_book.fetcher(store)
    source = fetch(plan_id)
    watch,budget = limited(store,check)
    plan,items,access,receipt,current = shelf_step.prepare(
        watch,store,Namespace(after=source["source"],resume=source["resume"]))
    valid(plan==source and 1<=count<=len(plan["order"]), "not_current")
    before = swap_mib()
    rows = []
    for i,request in enumerate(plan["order"][:count]):
        current()
        book, root = request["book"],request["root"]
        item = items[book-1]
        part = fetch(receipt["books"][item["edition"]])
        valid(not part["summary"]["counts"]["first"] and part["ordinal"]==book,
              "need_unopened_edition")
        row = dict(book=book,root=root,lines=request["lines"],reference_first=i%2==0)
        sequence = ("reference","empty") if not i%2 else ("empty","reference")
        for method in sequence:
            current()
            start = monotonic()
            if method=="reference":
                replay = compile_book.extend(store,watch,budget,current,item,access,part,root,0)
                valid(replay==part,"orphan_found")
            else:
                valid(first_packets.pristine(store,part,root,current,watch),"require_full_preflight")
            row[method] = round((monotonic()-start)*1000,2)
            current()
        rows.append(row)
        print("paired",row,flush=True)
    current()
    data = dict(plan=plan_id,rows=rows,reference_ms=round(sum(r["reference"] for r in rows),2),
                empty_ms=round(sum(r["empty"] for r in rows),2),swap_before=str(before),swap_after=str(swap_mib()),
                process_peak_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20,2),
                program=[sha(Path(p)) for p in (__file__,first_packets.__file__,compile_book.__file__)],
                calls=0,published=False,academic_acceptance=None)
    uid = key(data)
    store.put(uid,data)
    valid(fetch(uid)==data,"missing_report")
    current()
    print("verified",uid,{k:v for k,v in data.items() if k not in ("rows","program")},flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--plan",required=True)
    cli.add_argument("--books",required=True,type=int,choices=range(1,9))
    args = cli.parse_args()
    safe(lambda:protected("start-comparison",False,lambda check,store:run(check,store,args.plan,args.books)))

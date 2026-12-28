"""Paired long-chapter CPU/control run. Use only the same four already verified answers."""
from argparse import ArgumentParser, Namespace
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from books import compile_book, first_packets, shelf_step, shelf_session
from contexts.session import protected,safe,swap_mib
from d2_discourse_plan import key,sha,valid
from d2_scholar_trial import limited


class Sealed:
    """No mutating operations are delegated to the archive."""
    def __init__(self,store,holds):
        self.base = store
        self.hidden = set(holds)

    def get(self,handle):
        return None if handle in self.hidden else self.base.get(handle)

    def put(self,handle,value):
        valid(key(value)==handle and self.base.get(handle)==value,"not_identical")


class Budget:
    def __init__(self):
        self.calls = 0

    def before_request(self,n):
        valid(n==self.calls<4,"wrong_request")

    def after_receipt(self,n):
        self.calls += 1
        valid(n==self.calls<=4,"wrong_count")


class RecordedReader:
    def __init__(self,check,branch,batches):
        valid(batches==1,"expected_one_batch")
        self.calls = 0
        self.branch = branch

    def ask(self,job,h,prompt,body,schema,current,limit):
        from catalog.services.research.compilation_receipts import private_key
        current()
        valid(job=="ordered-role" and self.calls<4,"unexpected_generation")
        self.branch.store.hidden.remove(private_key(h))
        self.calls += 1
        return self.branch.get(h)

    def finish(self):
        valid(self.calls==4 and not self.branch.store.hidden,"different_packets")


def run(check,store,identifier):
    from catalog.services.research import book_compilation as bc,compilation_receipts as journal
    fetch = compile_book.fetcher(store)
    completion = fetch(identifier)
    intent = fetch(completion["session"])
    watch,budget = limited(store,check)
    valid(intent["program"]==shelf_session.programs() and completion["publication"] is False,"old_reader")
    _,items,access,receipt,current = shelf_step.prepare(
        watch,store,Namespace(after=completion["source"],resume=None))
    begin = swap_mib()
    metrics = []
    for step in completion["steps"]:
        if not step["first_only"]:
            continue
        part,expected = fetch(step["before"]),fetch(step["after"])
        item = items[step["book"]-1]
        valid(expected==fetch(receipt["books"][item["edition"]]) and step["calls"]==4,"changed_book")
        group = bc.select(part["summary"],step["root"])
        valid(first_packets.continuation(part,group),"not_continuation")
        old,new = (fetch(p["entry"]["ledger"])["replies"] for p in (part,expected))
        diff = new.keys()-old.keys()
        hidden = {journal.private_key(h) for h in diff}
        valid(len(hidden)==4 and all(store.get(h) is None and
              key(store.get(journal.private_key(h)))==new[h] for h in diff),"not_private")
        for sequence in (("full","window"),("window","full")):
            for method in sequence:
                current()
                t = monotonic()
                root = step["root"]
                if method=="full":
                    value = compile_book.extend(Sealed(store,()),watch,budget,current,item,access,part,root,0)
                else:
                    with patch.object(compile_book,"Reader",RecordedReader):
                        value = first_packets.stage(Sealed(store,hidden),watch,Budget(),current,item,access,part,root)
                elapsed = round(1000*(monotonic()-t))
                valid(value==expected and key(value)==step["after"],"different_result")
                current()
                metrics.append(dict(method=method,book=step["book"],lines=group["counts"]["lines"],
                                    step=step["after"],elapsed_ms=elapsed))
                print(method,step["book"],elapsed,flush=True)
    valid(metrics,"no_long_group")
    report = dict(receipt=identifier,runs=metrics,program=sha(Path(__file__)),swap_start=str(begin),
                  swap_end=str(swap_mib()),model_calls=0,publication=False,academic_acceptance=None)
    uid = key(report)
    store.put(uid,report)
    valid(fetch(uid)==report,"lost_trial")
    current()
    print("paired",uid,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--receipt",required=True)
    args = cli.parse_args()
    safe(lambda:protected("resume-comparison",False,lambda check,store:run(check,store,args.receipt)))

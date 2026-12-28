"""The same local reader for all arms. A displaced pair is never a graph input."""
from argparse import ArgumentParser
from time import sleep

from d2_transition_scan import TRIAL, MODEL, valid, safe, guarded, locked, key, freeze, protocol, experiments, identity
from d2_chapter_sequence import Reader


def run(check, store, args):
    from catalog.services.retrieval import argument_evidence as ev
    from d2_work import desk
    desk.verify_directory(TRIAL)
    plan = locked(TRIAL/"plan.json", args.seal)
    valid(plan["protocol"]==protocol(), "changed_code")
    reader = Reader(check,store,args.batches)
    results, calls = [], {}
    try:
        for book,records,current in experiments(check,store,plan["selection"]):
            cases = identity(book,records)
            valid(cases and cases == plan["cases"][len(results):len(results)+len(cases)], "wrong_case")
            for case,(_,a,b) in zip(cases,records,strict=True):
                handle, task, body, shape, limit = ev.request(book,a,b,MODEL)
                valid(case["input"]==handle, "request")
                answer = reader.ask("argument-check",handle,task,body,shape,current,limit)
                if answer is None:
                    print("remaining",len(plan["cases"])-len(results),flush=True)
                    return
                result = ev.bind(book,a,b,MODEL,answer)
                valid(calls.setdefault(handle,key(answer))==key(answer), "changed_answer")
                results.append(dict(input=handle,answer=key(answer),bound=key(result)))
                current()
                if not len(results)%4:
                    sleep(.35)
    finally:
        reader.finish()
    current()
    valid(len(results)==len(plan["cases"])==40, "incomplete")
    output = dict(plan=args.seal, results=results, calls=len(calls), state="unreviewed")
    print("results",freeze(TRIAL/"responses.json",output),len(results),len(calls),flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("seal")
    parser.add_argument("--batches",type=int,choices=range(11),default=0)
    args = parser.parse_args()
    safe(lambda:guarded("transition-run",lambda check,store:run(check,store,args)))

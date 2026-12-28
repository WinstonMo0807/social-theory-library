"""Declared simple fictional checks. No production data, outputs or human assessment."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books.shelf_session import BatchBudget
from contexts.session import protected,safe
from d2_discourse_plan import key,sha,valid,MODEL
from d2_ordered_controls import DISTRACTOR
from d2_ordered_units import Reader
from d2_scholar_trial import limited


def cases():
    from catalog.services.academic_reading import Page,Volume,digest
    from catalog.services.research import chapter_arguments as ca
    center = "我提出的判断是：三村改为无记名投票后，所有会议的出席人数均有上升。"
    boundary = "这一判断只适用于改制后第一年的村民会议。"
    for role,test in (
        ("依据","这一判断的依据是第一年三村每次会议的原始签到册，逐次对照均为增加。"),
        ("反证","第一年甲村有一次村民会议的出席人数反而减少了，这个反例直接推翻了上述判断。")):
        for swapped in (False,True):
            tail = [test,boundary,DISTRACTOR]
            if swapped:
                tail.reverse()
            lines = [center,*tail]
            sid = key(["fictional",lines])
            book = Volume(dict(work=sid,edition=sid,asset=sid,rev=sid,revision=sid,pages=4),
                          [Page(i,key([sid,i]),str(i),t,digest(t)) for i,t in enumerate(lines,1)],[])
            refs = tuple(book.evidence([(i,0,len(t))]) for i,t in enumerate(lines,1))
            passage = ca.Passage(book.snapshot,"synthetic",0,0,0,refs,("A","A","B","B"),
                                 frozenset([refs[0]["id"]]),())
            for reverse in range(2):
                yield book,passage,reverse,dict(test=lines.index(test),role=role,boundary=2,
                                                noise=lines.index(DISTRACTOR),voice="作者")


def assess(rows,expected):
    by_pos = {i:(role,other,state) for i,role,other,state in rows}
    valid(sorted(by_pos)==[1,2,3],"missing_control")
    main = by_pos[expected["test"]]
    edge = by_pos[expected["boundary"]]
    distractor = by_pos[expected["noise"]]
    return dict(screen=main[0]==expected["role"],direction=main==(expected["role"],expected["role"],"机器提议"),
                boundary=edge==("限定","限定","机器提议"),ignored=distractor[0]=="无直接联系",
                linked_noise=distractor[-1]=="机器提议")


def run(check,store,args):
    from catalog.services.research import argument_steps as steps,chapter_arguments as ca
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    from resource_cycle import inactive

    watch,budget = limited(store,check)
    samples = list(cases())
    plan = dict(code=[sha(Path(m)) for m in (__file__,ca.__file__,steps.__file__,ca.rv.__file__)],
                cases=[[steps.screen(b,w,MODEL,v)[0],gold] for b,w,v,gold in samples],
                model=MODEL,synthetic=True,academic_acceptance=None,publication=False)
    if not args.plan:
        valid(not args.generate,"freeze_controls")
        store.put(key(plan),plan)
        print("plan",key(plan),len(samples))
        return
    valid(plan==store.get(args.plan) and key(plan)==args.plan,"changed_controls")
    if args.generate and (mac_level()!=1 or not inactive() or resident(watch) or mac_level()!=1):
        raise InterruptedError("not_idle")
    reader = Reader(watch,store,int(args.generate))
    local = reader.chapter_budget = BatchBudget(budget,mac_level)
    result = []
    def ask(req):
        watch()
        fresh = store.get(req[0]) is None
        if fresh:
            if reader.calls>=reader.maximum:
                print("pending",len(result),reader.calls,flush=True)
                return None
            local.before_request(reader.calls)
        a = reader.ask("argument-control",*req[:4],watch,req[4])
        if fresh:
            local.after_receipt(reader.calls)
        valid(a==store.get(req[0]),"lost_control")
        return a

    try:
        for book,w,v,gold in samples:
            a = ask(steps.screen(book,w,MODEL,v))
            if a is None:
                return
            chain = [a]
            for req in steps.reasons(book,w,MODEL,v,a):
                extra = ask(req)
                if extra is None:
                    return
                chain.append(extra)
            raw,source,rows = steps.read(book,w,MODEL,v,chain)
            checks = assess(rows,gold)
            checks["voice"] = raw["发言"]==gold["voice"]
            checks["joint"] = all(checks[k] for k in ("voice","direction","boundary","ignored"))
            result.append(dict(receipts=source["receipts"],rows=rows,checks=checks))
    finally:
        reader.finish()
    watch()
    totals = Counter()
    for record in result:
        totals.update(record["checks"])
    obj = dict(plan=args.plan,results=result,totals=dict(totals),synthetic=True,publication=False,
               academic_acceptance=None)
    store.put(key(obj),obj)
    valid(obj==store.get(key(obj)) and len(result)==8,"lost_measure")
    print("control",key(obj),len(result),dict(totals),reader.calls)
    for i in (0,4):
        print(plan["cases"][i][1]["role"],[r["checks"] for r in result[i:i+4]])


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--plan")
    cli.add_argument("--generate",action="store_true")
    args = cli.parse_args()
    safe(lambda:protected("argument-controls",args.generate,lambda check,store:run(check,store,args)))

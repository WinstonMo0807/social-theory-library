"""Pair the frozen four-sentence diagnostic with twelve unrelated sentences appended.

No book, retrieval label or publication. Reopen, never regenerate, the short answers.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import argument_controls as short
from contexts import session
from d2_discourse_plan import MODEL, key, sha, valid


FILLERS = (
    "版权页列出的书号据初版核对，修订版的发行年月以扉页背面的著录为准。",
    "封面照片拍摄于秋季，画面里的石桥在本书付印时仍保留着旧有名称。",
    "插图按出现的先后次序编号，插图目录另行置于正文前。",
    "人名索引依姓氏笔画编排，同姓者再按名字的笔画数排序。",
    "凡地图上已经废弃的旧地名，统一列在书末的地名对照表内。",
    "装订时没有沿用前一版的布面书脊，纸张的规格也稍有变化。",
    "译者在再版时调整了第三章几处外文书目的拼写，并补齐了丛书名。",
    "各章脚注单独从一开始编号，编者所加的注释一律署明。",
    "开篇题辞的手迹由收藏者出借，原件现已送还，缩印时保留了边款。",
    "书末附有各种版本的封面缩图，供读者辨认。",
    "序言中的年代均按公历书写，旧历日期在注中另列。",
    "重印时重新校对了引文里的标点，正文的排版也略有调整。",
)


def extend(case):
    from catalog.services.academic_reading import Page, Volume, digest
    from catalog.services.research import chapter_arguments as ca
    book, w, v, gold = case
    lines = ["".join(book.verify(r)) for r in w.refs] + list(FILLERS)
    valid(len(lines)==16 and w.anchor==0, "changed_control")
    sid = key(["fictional-length",lines])
    long = Volume(dict(work=sid,edition=sid,asset=sid,rev=sid,revision=sid,pages=len(lines)),
                  [Page(i,key([sid,i]),str(i),t,digest(t)) for i,t in enumerate(lines,1)],[])
    refs = tuple(long.evidence([(i,0,len(t))]) for i,t in enumerate(lines,1))
    window = ca.Passage(long.snapshot,w.group,w.run,w.first,w.anchor,refs,w.packets+("B",)*12,
                        frozenset([refs[0]["id"]]),())
    return long,window,v,gold


def freeze(cases, parent, fetch):
    from catalog.services.research import argument_steps as steps, chapter_arguments as ca
    def request(case):
        b,w,v,gold = case
        return steps.screen(b,w,MODEL,v)
    code = [sha(Path(m.__file__)) for m in (short,ca,steps,ca.rv)]
    before = dict(code=code,cases=[[request(c)[0],c[3]] for c in cases],
                  model=MODEL,synthetic=True,academic_acceptance=None,publication=False)
    valid(len(cases)==8 and key(before)==parent and fetch(parent)==before,"changed_short_plan")
    pairs = []
    for case in cases:
        a,b = request(case),request(extend(case))
        valid(a[1]==b[1] and a[4]==b[4] and a[2]==dict(b[2],原文=b[2]["原文"][:4]),
              "changed_prefix")
        pairs.append([a[0],b[0]])
    valid(len({h for pair in pairs for h in pair})==16,"duplicate_control")
    return dict(parent=parent,pairs=pairs,code=sha(Path(__file__)),model=MODEL,
                synthetic=True,academic_acceptance=None,publication=False)


def evaluate(case,ask):
    from catalog.services.research import argument_steps as steps
    b,w,v,gold = case
    first = ask(steps.screen(b,w,MODEL,v))
    if first is None:
        return
    chain = [first]
    for req in steps.reasons(b,w,MODEL,v,first):
        extra = ask(req)
        if extra is None:
            return
        chain.append(extra)
    raw,source,rows = steps.read(b,w,MODEL,v,chain)
    checks = short.assess(rows[:3],gold)
    checks["voice"] = raw["发言"]==gold["voice"]
    checks["joint"] = all(checks[k] for k in ("voice","direction","boundary","ignored"))
    return dict(receipts=source["receipts"],rows=rows,checks=checks)


def replay(cases,parent,reference,fetch,check):
    result = []
    for case in cases:
        check()
        row = evaluate(case,lambda r:fetch(r[0]))
        if row is None:
            valid(not reference,"missing_reference_answer")
            print("short_pending",len(result),0)
            return
        result.append(row)
    totals = Counter()
    for r in result:
        totals.update(r["checks"])
    expected = dict(plan=parent,results=result,totals=dict(totals),synthetic=True,
                    publication=False,academic_acceptance=None)
    if not reference:
        print("reference_required",key(expected),0)
        return
    valid(len(result)==8 and key(expected)==reference and fetch(reference)==expected,"changed_reference")
    return result


def compare(before,after):
    from catalog.services.research.chapter_arguments import ROLES
    valid([r[0] for r in before["rows"]]==list(range(1,4)) and
          [r[0] for r in after["rows"]]==list(range(1,16)),"incomplete_pair")
    extras = after["rows"][3:]
    counts = Counter(added=len(extras),
                     nominated=sum(r[1] in ROLES for r in extras),
                     expanded=sum(r[2] is not None for r in extras),
                     retained=sum(r[3]=="机器提议" for r in extras))
    for old,new in zip(before["rows"],after["rows"][:3],strict=True):
        counts.update(screen_changed=int(old[1]!=new[1]),detail_changed=int(old[2]!=new[2]),
                      lost=int(old[3]=="机器提议" and new[1:]!=old[1:]),
                      gained=int(new[3]=="机器提议" and new[1:]!=old[1:]))
    for name,value in before["checks"].items():
        counts.update({label+"_"+name:int(flag) for label,flag in
                       (("short",value),("long",after["checks"][name]))})
    return counts


def room_for_model(sample):
    # Only for this 24 GiB host. The preceding same-model run grew by up to 7.4 GiB.
    used = sample.get("memory")
    return sample.get("pressure")=="normal" and type(used) is int and 0 < used <= 24*2**30-7680*2**20


def run(check,store,args):
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    from resource_cycle import inactive
    def normal():
        check()
        if session.pressure_level()!=1:
            raise InterruptedError("not_idle")
    watch,budget = short.limited(store,normal)
    cases = list(short.cases())
    plan = freeze(cases,args.short_plan,store.get)
    if not args.plan:
        valid(not args.generate and not args.reference,"freeze_before_generation")
        store.put(key(plan),plan)
        print("plan",key(plan),len(cases))
        return
    valid(key(plan)==args.plan and store.get(args.plan)==plan,"changed_length_plan")
    valid(not args.generate or args.reference,"reference_required")
    before = replay(cases,args.short_plan,args.reference,store.get,watch)
    if not before:
        return
    if args.generate:
        budget.measure(0,"before_lease")
        if (mac_level()!=1 or not inactive() or resident(watch) or mac_level()!=1
                or not room_for_model(budget.previous)):
            raise InterruptedError("not_idle")
    reader = short.Reader(watch,store,int(args.generate))
    local = reader.chapter_budget = short.BatchBudget(budget,mac_level)
    def ask(req):
        watch()
        cached = store.get(req[0])
        if cached is not None:
            return cached
        if reader.calls>=reader.maximum:
            return None
        local.before_request(reader.calls)
        value = reader.ask("argument-length",*req[:4],watch,req[4])
        local.after_receipt(reader.calls)
        valid(value is not None and value==store.get(req[0]),"lost_length_answer")
        return value
    result = []
    totals = Counter()
    try:
        for case,old in zip(cases,before,strict=True):
            row = evaluate(extend(case),ask)
            if row is None:
                print("pending",len(result),reader.calls,flush=True)
                return
            delta = compare(old,row)
            totals.update(delta)
            result.append(dict(row,comparison=dict(delta)))
    finally:
        reader.finish()
    watch()
    valid(len(result)==8 and totals["added"]==96,"incomplete_length")
    obj = dict(plan=args.plan,reference=args.reference,results=result,totals=dict(totals),
               synthetic=True,academic_acceptance=None,publication=False)
    store.put(key(obj),obj)
    print("length",key(obj),dict(totals),reader.calls)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--short-plan",required=True)
    cli.add_argument("--plan")
    cli.add_argument("--reference")
    cli.add_argument("--generate",action="store_true")
    args = cli.parse_args()
    session.START = min(session.START,session.Decimal("3969.94"))
    session.safe(lambda:session.protected("argument-length",args.generate,lambda check,store:run(check,store,args)))

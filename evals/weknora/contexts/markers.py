"""A sealed list of unique source windows, one guarded local batch at a time."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from contexts import position_ablation as order
from contexts.session import protected,safe
from d2_discourse_plan import key,sha,valid
from d2_ordered_units import BASE,MODEL,Reader,desk
from d2_scholar_trial import limited

# These are constructed controls, never quotations in the shelf. Each rule is a set of
# literal substrings that must occur together in a single, exactly locatable extract.
TARGETS = dict(self=(("我","主张"),()),reversal=(("我","否认"),()),
               account=(("林舟","答"),()),cited=(("方宁","写"),()),
               limited=((),("仅在","灾荒年份")),missing=((),()))
# Same focus twice, with and without misleading neighbours. No labels in model inputs.
BOUNDARIES = (
    ("译者指出，此处的单位是家庭。",("译者","指出"),()),
    ("这个假说只适用于迁移前的住户。",(),("只适用","迁移前","住户")),
    ("We argue that the comparison holds only for rented farms.",("We","argue"),("only","rented farms")),
    ("修订本附录收录三份问卷。",(),()),
)
LEFT = "另一位研究者回答，这项推断没有资料支持。"
RIGHT = "仅在沿海城镇，样本的年龄结构才发生变化。"


def synthetic(md,watch,store):
    trials = []
    for name,focus,*_ in order.controls.ADDITIONAL:
        for reverse in (False,True):
            texts = [focus,order.controls.OTHER]
            if reverse:
                texts.reverse()
            trials.append(("paired",texts,"","",TARGETS[name]))
    for focus,speech,scope in BOUNDARIES:
        for adjacent in (False,True):
            trials.append(("surrounded" if adjacent else "single",[focus],
                           LEFT if adjacent else "",RIGHT if adjacent else "",(speech,scope)))
    def evaluate(req,desired,answer):
        raw = md.decode(req,MODEL,answer)
        body = req[2]["正文"]
        scored = {}
        for (name,field),need in zip(md.FIELDS.items(),desired,strict=True):
            given = raw[name]
            hits = [t for t in given if sum(line.count(t) for line in body)==1]
            good = bool(need and len(given)==len(hits)==1 and all(bit in hits[0] for bit in need))
            label = field+("_present" if need else "_absent")
            scored[label] = 1
            scored[label+"_ok"] = int(good if need else not given)
            scored[field+"_unbound"] = len(given)-len(hits)
        scored["both_ok"] = int(sum(v for k,v in scored.items() if k.endswith("_ok"))==2)
        return scored
    book = SimpleNamespace(snapshot=key(["artificial",md.VERSION]))
    rows = []
    for group,focus,before,after,targets in trials:
        req = md.request(book,MODEL,key([focus,before,after]),focus,before,after)
        rows.append((group,req,lambda ans,r=req,t=targets:(evaluate(r,t,ans),None)))
    valid(len(rows)==20,"changed_controls")
    return rows,dict(control=key(trials)),watch


def advance(args,check,store):
    from catalog.services.research import reading_markers as md
    watch,budget = limited(store,check)
    job = md.VERSION+"-"+args.group
    log = BASE/(job+".status.jsonl")
    initial = desk.last(log)
    files = [Path(p) for p in (md.__file__,md.book_review.__file__,md.origin.__file__,md.rr.__file__,
                              order.__file__,__file__)]
    if args.group=="shelf":
        from contexts import marker_shelf
        files.append(Path(marker_shelf.__file__))
        rows,origin,fresh = marker_shelf.prepare(md,watch,store)
    else:
        rows,origin,fresh = synthetic(md,watch,store)
    def authorize():
        fresh()
        valid(desk.last(log)==initial,"moved")
    authorize()
    code = {p.name:sha(p) for p in files}
    handles = [req[0] for _,req,_ in rows]
    plan = key([job,MODEL,code,origin,handles])
    valid(handles and len(handles)==len(set(handles)),"duplicate_request")
    if initial:
        valid(initial["plan"]==plan,"different_plan")
    if args.plan:
        valid(initial and args.plan==plan and args.after==initial["checkpoint"],"stale_permission")
    def read(generate):
        if generate:
            order.available(watch)
        reader = Reader(watch,store,int(generate))
        reader.chapter_budget = budget
        groups,bindings = {},{}
        try:
            for group,req,evaluate in rows:
                watch()
                h = req[0]
                raw,digest = order.resolve(reader,budget,authorize,job,req)
                sample = groups.setdefault(group,Counter())
                sample["total"]+=1
                state = "pending" if digest is None else "truncated" if raw is None else "complete"
                sample[state]+=1
                proof = None
                if raw is not None:
                    result,proof = evaluate(raw)
                    sample.update(result)
                bindings[h] = dict(group=group,state=state,response=digest,proof=proof,limit=req[-1])
        finally:
            reader.finish()
        valid(reader.calls<=4,"batch_limit")
        counts = {k:dict(v) for k,v in groups.items()}
        authorize()
        return dict(job=job,code=code,origin=origin,model=MODEL,plan=plan,bindings=bindings,
                    counts=counts,pending=sum(c["pending"] for c in groups.values()),
                    academic_acceptance=None)
    current = read(False)
    if initial:
        old = store.get(initial["checkpoint"])
        valid(old and old["plan"]==plan and key(old)==initial["checkpoint"] and
              all(current["bindings"][h]==v for h,v in old["bindings"].items() if v["response"]),
              "lost_response")
    else:
        valid(current["pending"]==len(rows),"unregistered_replay")
    if args.plan and current["pending"] and key(current)==args.after:
        before = current["pending"]
        current = read(True)
        valid(current["pending"]<before,"unchanged")
    stamp = key(current)
    store.put(stamp,current)
    authorize()
    if not initial or initial["checkpoint"]!=stamp:
        desk.append(BASE,log.name,dict(plan=plan,checkpoint=stamp,pending=current["pending"]))
    print("plan",plan,"checkpoint",stamp,"pending",current["pending"],flush=True)
    if not current["pending"]:
        print(current["counts"],flush=True)


if __name__=="__main__":
    p = ArgumentParser()
    p.add_argument("group",choices=("control","shelf"))
    p.add_argument("--plan")
    p.add_argument("--after")
    args = p.parse_args()
    if bool(args.plan)!=bool(args.after):
        p.error("One batch requires both plan and checkpoint")
    safe(lambda:protected("reading-markers-"+args.group,bool(args.plan),lambda c,s:advance(args,c,s)))

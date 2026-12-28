"""Post-opening controls. Replay immutable source readings, no model or server operations."""
from collections import Counter,defaultdict
from functools import lru_cache
from statistics import median
from time import monotonic,sleep

from d2_comparison_sample import FOLDER,shelf,safe,guarded,valid,key,locked,freeze
from d2_comparison_matrix import PLAN,protocol
from d2_comparison_score import combine,address,rank,quantiles

SCORES = "88955a6718c29c58f5653007f9f92aa08f551a9661a20694c507c6c495b404c3"


def evaluate(rows,target):
    values = dict()
    for field,part in (("primary","p"),("related","r")):
        values[part] = int(bool(rank(rows,target[field]["passage"])))
        values[part+"line"] = int(bool(rank(rows,target[field]["line"])))
    values["both"] = values["p"]*values["r"]
    values["lines"] = values["pline"]*values["rline"]
    return values


def attributed(rows,target):
    return {side:int(bool(rank([address(row) for row in rows if row["side"]==side],target[part]["line"])))
            for side,part in (("first","primary"),("second","related"))}


def controls(check,store):
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval import comparison_reading as cr
    from django.contrib.auth import get_user_model
    from readonly import g
    from matched_shelf import verified
    scores = locked(FOLDER/"scores.json",SCORES)
    prepared = locked(FOLDER/"prepared.json",scores["input"])
    live = locked(FOLDER/"live.json",prepared["live"])
    data,orders,prompts = protocol(check,live["seal"],live["results"])
    targets = locked(FOLDER/"answers.json",locked(FOLDER/"plan.json",PLAN)["answers"])
    pairs = locked(FOLDER/"pairs.json",data["pairs"])
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    items,statuses,current = shelf(check)
    allowed = {v["edition"]:v for v in items}
    metrics = {name:defaultdict(Counter) for name in scores["groups"]}
    trace,counts = {},Counter()
    population,possible,times = [],[],[]
    for i,(uid,qid) in enumerate(pairs.items(),1):
        current()
        user.refresh_from_db(fields=["is_active"])
        valid(user.is_active,"access")
        prompt,target = prompts[qid],targets[uid]
        expected = scores["trace"][qid]
        _,record = combine(store,qid,live,orders)
        valid(verified(g,record["pool"],statuses,allowed,check)==record["refs"],"index")
        seeds = {label:[{f:record["refs"][d][f] for f in ("edition","asset","revision","segments")}
                       for d in record[k][:3]]
                 for label,k in (("native","pool"),("ranked","order"))}
        @lru_cache(maxsize=3)
        def book(ed):
            return authorized_volume(allowed[ed],statuses,check,raw_only=True)
        for part in ("primary","related"):
            ref = target[part]
            b = book(ref["line"]["edition"])
            b.verify(ref["line"])
            valid(b.verify(ref["passage"])==[prompt.word],"changed")
        def opened(item,*_):
            return book(item["edition"])
        # Form alone with the earlier selector and the same page and role checks.
        literal = cr.ar.collect(user,prompt.word,check,editions=sorted(allowed),explicit=[prompt.word])
        pool = literal["rows"]
        n = len(pool)
        population.append(n)
        valid(n==record["extra"]["matches"] and all(not r["shared"] for r in pool),"literal")
        allrows = [dict(edition=r["edition"],revision=allowed[r["edition"]]["rev"],
                        asset=allowed[r["edition"]]["asset"],
                        segments=[dict(page_number=r["page"],start=r["start"],end=r["end"])]) for r in pool]
        supported = evaluate(allrows,target)
        counts.update({"scan_"+name:v for name,v in supported.items()})
        k = min(n,3)
        possible.append(k*(k-1)/(n*(n-1)) if supported["both"] and n>=2 else 0)
        results = {}
        for name,seed in (("literal",[]),("native_literal",seeds["native"]),
                          ("ranked_literal",seeds["ranked"])):
            extra = cr.ar.expand(user,literal,seed,check,open_book=opened)
            results[name]=evaluate(seed+[address(v) for v in extra],target)
        # Hold the raw form fixed, then ask both questions with and without three original leads.
        for name,seed in (("alone",[]),("native",seeds["native"]),("ranked",seeds["ranked"])):
            start = monotonic()
            actual = cr.supplement(prompt,user,sorted(allowed),seed,check,open_book=opened)
            if name=="alone":
                times.append(1000*(monotonic()-start))
            rows = actual["contexts"]
            if name=="ranked":
                valid(rows==record["extra"]["contexts"],"replay")
            extra = [address(v) for v in rows]
            measure = evaluate(seed+extra,target)
            matches = attributed(rows,target)
            results[name] = dict(measure,**matches,assigned=matches["first"]*matches["second"])
        valid(all(results["ranked"][k]==expected["arms"]["dual"][m] for k,m in
                  [("both","bothplus"),("lines","bothlineplus"),("p","pplus"),("r","rplus")]),"score")
        for label in ["all",expected["kind"]]+([] if expected["copy8"] else ["no8"]):
            for name,value in results.items():
                metrics[label][name].update(value)
        trace[qid]=dict(size=n,results=results)
        book.cache_clear()
        if not i%4:
            print("checked",i,flush=True)
            sleep(.4)
    current()
    counts.update(min=min(population),median=median(population),max=max(population),
                  not_more_than_six=sum(n<=6 for n in population))
    report = dict(source=SCORES,posthoc=True,metrics=metrics,trace=trace,population=counts,
                  unconditioned_expected_pairs=sum(possible),warm_only=quantiles(times))
    print("posthoc",freeze(FOLDER/"posthoc.json",report),dict(counts),sum(possible),quantiles(times))
    for group,by_name in metrics.items():
        print(group,[(k,v["both"],v["lines"],v["assigned"]) for k,v in by_name.items()])


if __name__=="__main__":
    safe(lambda:guarded("comparison-controls",controls))

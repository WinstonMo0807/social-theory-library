"""Freeze all reading lists and masked review packets before opening the two-location key."""
from collections import Counter,defaultdict
from functools import lru_cache
import sys
import time
from unittest.mock import patch

from d2_comparison_sample import guarded,safe,FOLDER,BASE,key,locked,freeze,valid,shelf
from d2_comparison_questions import copy8
from d2_comparison_matrix import protocol,ARMS,PLAN
from d2_return_diagnostic import ready
from d2_return_score import measures,hits,rank,quantiles
from d2_return_packet import mix
from d2_paired_queue import card
import d2_four


def combine(store,qid,online,orders):
    def read(pair):
        k,stamp = pair
        row = store.get(k)
        valid(key(row)==stamp and row["seal"]==online["seal"] and row["query"]==qid,"entry")
        return row
    row = read(orders[qid])
    live = read(online["entries"][qid])
    valid(sorted(live["pool"])==sorted(live["order"])==sorted(live["refs"]) and
          len(live["pool"])<=32,"pool")
    for k,r in live["refs"].items():
        valid(row["refs"].setdefault(k,r)==r,"ref")
    row["arms"].update(D2=row["deep"],HTTP=live["pool"][:20],STLrank=live["order"][:20])
    valid(set(row["arms"])==set(ARMS),"arms")
    return row,live


def prepare(check,store,pin):
    from readonly import g
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval import comparison_reading as cr
    from reading.academic_reference import research_reference
    from django.contrib.auth import get_user_model
    from matched_shelf import verified
    online = locked(FOLDER/"live.json",pin)
    _,orders,prompts = protocol(check,online["seal"],online["results"])
    valid(len(prompts)==24 and online["entries"].keys()==prompts.keys(),"coverage")
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    items,statuses,current = shelf(check)
    allowed = {v["edition"]:v for v in items}
    scope = {k:v["revision"] for k,v in allowed.items()}
    packets,controls,counts = [],{},Counter()
    for i,(qid,prompt) in enumerate(prompts.items(),1):
        current()
        user.refresh_from_db(fields=["is_active"])
        valid(user.is_active,"access")
        row,live = combine(store,qid,online,orders)
        ids = set(live["pool"]).union(*row["arms"].values())
        valid(verified(g,sorted(ids),statuses,allowed,check)=={k:row["refs"][k] for k in ids},"source")
        seeds = [row["refs"][k] for k in live["order"][:3]]
        @lru_cache(maxsize=3)
        def reopen(ed):
            return authorized_volume(allowed[ed],statuses,check,raw_only=True)
        def opened(item,*_):
            return reopen(item["edition"])
        new = live["extra"]["contexts"]
        books = {v["line"]["edition"]:reopen(v["line"]["edition"]) for v in new}
        notebook = cr.projection(new,books)
        valid(notebook.dependency_map()==live["blocks"] and not notebook.graph.collection(kind="reading_lead"),
              "notes_changed")
        counts.update(notes=len(notebook.notes),dependencies=len(notebook.proofs))
        for k in notebook.proofs:
            check()
            other = cr.projection(new,books,withdrawn=[k])
            valid(set(other.graph.nodes)==set(notebook.graph.nodes)-notebook.graph.affected([k]),"withdrawal")
        del books,notebook
        field = cr.ar.collect(user,prompt.original,check,editions=sorted(allowed),explicit=[prompt.word])
        valid((field["pages"],len(field["rows"]))==(live["extra"]["pages"],live["extra"]["matches"]),
              "scan")
        old = cr.ar.expand(user,field,seeds,check,open_book=opened)
        controls[qid]=old
        del field
        more = {}
        for item in [*new,*old]:
            ref = item["line"]
            reader = research_reference(user,reopen(ref["edition"]),ref)
            valid(reader["proof"]==ref["id"] and not item["publication_eligible"],"reader")
            more[ref["id"]]=ref
        reopen.cache_clear()
        with patch.object(d2_four,"ARMS",ARMS):
            entry = card(row,qid,pin,scope)
        extra = [dict(line=v,role=None,speaker=None,related=None,qualified=None) for v in more.values()]
        packet = mix(qid,entry["assessment"],entry["candidates"],extra)
        packets.append(packet)
        counts.update(anchors=len(entry["candidates"]),masked=len(packet["candidates"]),old=len(old))
        if not i%4:
            print("checked",i,flush=True)
            time.sleep(.4)
    current()
    entries = [v["id"] for p in packets for v in p["candidates"]]
    valid(len(entries)==len(set(entries)),"duplicate")
    masked = dict(seal=pin,scope=scope,prompts={k:v.original for k,v in prompts.items()},
                  items=sorted(packets,key=lambda v:v["assessment"]))
    payload = dict(live=pin,control=freeze(FOLDER/"control.json",controls),summary=counts,
                   masked=freeze(BASE/"paired-review-comparison-1.json",masked))
    print("prepared",freeze(FOLDER/"prepared.json",payload),"masked",payload["masked"],dict(counts),flush=True)


def address(record):
    r = record["line"]
    return dict(edition=r["edition"],revision=r["rev"],asset=r["asset"],segments=r["segments"])


def extra_counts(rows,extra,target):
    result = {}
    lines6,linesplus = [],[]
    for part,label in (("primary","p"),("related","r")):
        t = target[part]
        lines6.append(bool(rank(rows[:6],t["line"])))
        linesplus.append(bool(rank(rows[:3]+extra,t["line"])))
        result[label+"line6"] = int(lines6[-1])
        result[label+"lineplus"] = int(linesplus[-1])
    result["bothline6"] = int(all(lines6))
    result["bothlineplus"] = int(all(linesplus))
    return result


def score(check,store,pin):
    from readonly import g
    from catalog.services.academic_reading import authorized_volume
    from matched_shelf import verified
    pack = locked(FOLDER/"prepared.json",pin)
    control = locked(FOLDER/"control.json",pack["control"])
    masked = locked(BASE/"paired-review-comparison-1.json",pack["masked"])
    live = locked(FOLDER/"live.json",pack["live"])
    data,orders,prompts = protocol(check,live["seal"],live["results"])
    plan = locked(FOLDER/"plan.json",PLAN)
    answers = locked(FOLDER/"answers.json",plan["answers"])
    pairs = locked(FOLDER/"pairs.json",data["pairs"])
    valid(set(pairs.values())==control.keys()==prompts.keys() and answers.keys()==pairs.keys() and
          set(prompts)=={r["question"] for r in masked["items"]},"completeness")
    items,statuses,current = shelf(check)
    allowed = {v["edition"]:v for v in items}
    valid(masked["scope"]=={k:v["revision"] for k,v in allowed.items()},"changed")
    usage,trace,times = Counter(),{},defaultdict(list)
    groups = {name:defaultdict(Counter) for name in ("all","within","across","no8")}
    for i,(uid,qid) in enumerate(pairs.items(),1):
        current()
        target = answers[uid]
        prompt = prompts[qid]
        valid(prompt.word==target["term"],"word")
        row,remote = combine(store,qid,live,orders)
        ids = set(remote["pool"]).union(*row["arms"].values())
        valid(verified(g,sorted(ids),statuses,allowed,check)=={k:row["refs"][k] for k in ids},"stale")
        copy,stages = False,{}
        for part,label in (("primary","p"),("related","r")):
            source = target[part]
            book = authorized_volume(allowed[source["line"]["edition"]],statuses,check,raw_only=True)
            text, = book.verify(source["line"])
            valid(book.verify(source["passage"])==[prompt.word],"term")
            copy = copy or copy8(prompt.original,text)
            usage[label+"ready"]+=int(ready(book,source,check,g,allowed,statuses))
            stages[label] = hits(row,source)
            del book
        m = {}
        for arm,order in row["arms"].items():
            rows = [row["refs"][k] for k in order]
            measurements = measures(rows,target,[])
            measurements["both1"] = int(measurements["p1"] and measurements["r1"])
            measurements.update(extra_counts(rows,[],target))
            measurements = {k:v for k,v in measurements.items() if "plus" not in k and k not in ("gain","loss")}
            for label,stage in stages.items():
                if arm in stage:
                    measurements[label+"raw"]=int(stage[arm]["raw"])
                    measurements[label+"pool"]=int(stage[arm]["pool"])
                if arm in ("HTTP","STLrank"):
                    part = "primary" if label=="p" else "related"
                    measurements[label+"pool"]=int(bool(rank([row["refs"][k] for k in remote["pool"]],
                                                               target[part]["passage"])))
            m[arm] = measurements
            if arm=="STLrank":
                for name,supplement in [("single",control[qid]),("dual",remote["extra"]["contexts"])]:
                    extra = [address(v) for v in supplement]
                    valid(len(extra)<=3,"budget")
                    values = measures(rows,target,extra)
                    values.update(extra_counts(rows,extra,target))
                    m[name] = values
        usage.update(questions=1,copy8=int(copy),tokens=row["tokens"],pool=len(remote["pool"]),
                     rank_windows=remote["windows"],pages=remote["extra"]["pages"],
                     mentions=remote["extra"]["matches"],unfilled=len(remote["extra"]["unfilled"]),
                     D2_changes=int(row["arms"]["C"]!=row["arms"]["D2"]))
        for name,v in {**remote["profile"],**remote}.items():
            if name.endswith("_ms"):
                times[name].append(v)
        for name in ("S","W","D","graph_with_proofs"):
            if row["times"].get(name) is not None:
                times[name].append(row["times"][name])
        times["embedding_ms"].append(row["embedding_ms"])
        for group in ["all",target["kind"]]+([] if copy else ["no8"]):
            for name,values in m.items():
                groups[group][name].update(values)
        trace[qid]=dict(kind=target["kind"],copy8=copy,arms=m)
        if not i%4:
            print("scored",i,flush=True)
            time.sleep(.4)
    current()
    timings = {name:quantiles(v) for name,v in times.items()}
    report = dict(input=pin,usage=usage,groups=groups,trace=trace,timing=timings,judgments=None)
    print("scores",freeze(FOLDER/"scores.json",report),dict(usage),timings)
    for k,v in groups["all"].items():
        if k in ARMS:
            print(k,*[v[j] for j in "p3 r3 p6 r6 both6 p20 r20 both20 bothline6".split()])
        else:
            print(k,*[v[j] for j in "pplus rplus bothplus bothlineplus gain loss".split()])


if __name__=="__main__":
    method,pin = sys.argv[1:]
    fn = {"prepare":prepare,"score":score}[method]
    safe(lambda:guarded("comparison-"+method,lambda check,store:fn(check,store,pin)))

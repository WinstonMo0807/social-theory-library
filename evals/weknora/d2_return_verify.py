"""Read-only replay of the seventh paired study. No generation, no networked ranker or score writes."""
from collections import Counter
import time

from d2_return_context import inputs,combined
from d2_return_sample import BASE,FOLDER,key,locked,valid,guarded,safe,shelf
from d2_return_matrix import LOCK,POLICY
from d2_return_packet import mix
from d2_return_score import measures,quantiles,hits,rank
from d2_return_diagnostic import SCORE

DIAGNOSTIC = "e4cb8c6a1fa989ab3a656cd8893536f966fca8cc0c6b2902e7ee48b8f716c05b"


def verify(check,store):
    from blind_review import read, RETURN
    from catalog.services.academic_reading import authorized_volume
    from matched_shelf import verified
    from readonly import g
    items,statuses,current = shelf(check)
    allowed = {v["edition"]:v for v in items}
    diagnostic = locked(FOLDER/"diagnostic.json",DIAGNOSTIC)
    score = locked(FOLDER/"scores.json",SCORE)
    valid(diagnostic["scores"]==SCORE and score["judgments"] is None,"wrong_study")
    contexts = locked(FOLDER/"supplement.json",score["input"])
    data,http,entries,queries = inputs(check,contexts["online"])
    plan = locked(FOLDER/"plan.json",data["plan"])
    lock = locked(FOLDER/"questions.lock.json",LOCK)
    valid(lock["plan"]==data["plan"] and lock["questions"]==data["questions"] and
          lock["pairs"]==data["pairs"],"wrong_plan")
    origins = locked(FOLDER/"answers.json",plan["answers"])
    pairs = locked(FOLDER/"pairs.json",data["pairs"])
    valid(pairs.keys()==origins.keys() and set(pairs.values())==queries.keys(),"pairing")
    masked = read("paired-review-return-1.json",RETURN)
    queue = locked(FOLDER/"review.json",contexts["queue"])
    packets = [mix(v["question"],v["assessment"],v["candidates"],v["contexts"]) for v in queue]
    valid(masked["seal"]==score["input"] and masked["prompts"]==queries and
          masked["scope"]=={ed:v["revision"] for ed,v in allowed.items()} and
          masked["items"]==sorted(packets,key=lambda v:v["assessment"]),"masked")
    elapsed,impact = [],Counter()
    docs,recall = Counter(),Counter()
    for i,(uid,qid) in enumerate(pairs.items(),1):
        current()
        target = origins[uid]
        book = authorized_volume(allowed[target["primary"]["line"]["edition"]],statuses,check,raw_only=True)
        row,online = combined(store,qid,http,entries)
        handle,stamp = contexts["entries"][qid]
        ctx = store.get(handle)
        valid(key(ctx)==stamp and ctx["query"]==qid and ctx["seal"]==contexts["seal"],"supplement")
        elapsed.append(online["elapsed"])
        ids = set().union(*row["arms"].values())
        valid(verified(g,sorted(ids),statuses,allowed,check)=={k:row["refs"][k] for k in ids},"stale")
        trace = score["trace"][qid]["arms"]
        for name in POLICY["arms"]:
            ranked = [row["refs"][d] for d in row["arms"][name]]
            extra = [dict(edition=r["edition"],revision=r["rev"],asset=r["asset"],segments=r["segments"])
                     for e in ctx["extra"][name] for r in [e["line"]]]
            m = measures(ranked,target,extra)
            valid(all(trace[name][k]==v for k,v in m.items()),"wrong_score")
            docs[name]+=len(ranked)
            docs["extra_"+name]+=len(extra)
        changed = set(row["ids"]["W_pool"])-set(row["ids"]["D_pool"])
        added = set(row["ids"]["D_pool"])-set(row["ids"]["W_pool"])
        valid(sorted(changed)==row["displaced"] and sorted(added)==row["entered"],"pipeline")
        impact.update(removed=len(changed),added=len(added))
        for part,label in (("primary","p"),("related","r")):
            source = target[part]
            book.verify(source["line"])
            valid(book.verify(source["passage"])==[target["term"]],"changed_source")
            routes = hits(row,source)
            for arm,v in routes.items():
                valid(all(trace[arm][label+stage]==v[stage] for stage in ("raw","pool")),"route")
            for a,b in (("C","D"),("A","C"),("B","C"),("HTTP","C")):
                for depth in ("3","20"):
                    recall[a+"-"+b+"_"+label+depth+"_"+str(trace[a][label+depth])+
                           str(trace[b][label+depth])]+=1
            if routes["C"]["pool"] and not routes["D"]["pool"]:
                valid(rank([row["refs"][k] for k in changed],source["passage"]),"not_displaced")
                impact[label+"_pool_loss"]+=1
                impact[label+"_top20_lost_with_pool"]+=trace["C"][label+"20"]
            impact[label+"_pool_gain"]+=int(routes["D"]["pool"] and not routes["C"]["pool"])
        del book
        if not i%4:
            check()
            time.sleep(.3)
    current()
    print("questions",len(queries),"masked",sum(len(v["candidates"]) for v in packets),
          "validated_http_ms",quantiles(elapsed),dict(docs))
    print("C_to_D",dict(impact))
    for a,b in (("C","D"),("A","C"),("B","C"),("HTTP","C")):
        for part in ("p3","p20","r20"):
            print(a,b,part,"both / left only / right only / neither",
                  *(recall[a+"-"+b+"_"+part+"_"+outcome] for outcome in ("11","10","01","00")))


if __name__=="__main__":
    safe(lambda:guarded("return-verify",verify))

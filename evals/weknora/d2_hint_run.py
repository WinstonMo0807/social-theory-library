"""Three live orders on the same new sources. Diagnostic control costs are explicitly separate."""
from collections import Counter, defaultdict
import sys
import time
from unittest.mock import patch

from d2_hint_sample import FOLDER,signature,locked,key,valid,guarded,safe
from d2_bound_service import ROOT,BASE,run,freeze,log
from d2_shelf_checks import load,meter,quantiles
from d2_unseen import shelf
from d2_terms_score import measure
from d2_unseen_score import contains


def questions(receipt):
    # Only join the two generated prompt fields. Do not open locations or treat a cue as scope.
    from catalog.services.retrieval.edition_question import Question
    lock=locked(FOLDER/"questions.lock.json",receipt)
    inputs=locked(FOLDER/"queries.json",lock["questions"])
    pairs=locked(FOLDER/"pairs.json",lock["pairs"])
    prompts={}
    for pair in pairs.values():
        qid=pair["plain"]
        q=inputs[qid]
        context=inputs[pair["title"]]
        name=context[len("相关书目线索《"):-len(q)-len("》。")]
        prompt=Question(q,name)
        valid(prompt.recall_text==context and name.strip() and key(["trial-2",q])==qid,"question")
        prompts[qid]=prompt
    valid(len(prompts)==12 and len(inputs)==24,"inputs")
    return prompts


def execute(c,config,folder,sample):
    from readonly import g
    from theory_jobs import Archive
    from d2_model_probe import usage
    from django.contrib.auth import get_user_model
    from django.conf import settings
    from urllib.parse import urlsplit
    from catalog.services.retrieval.edition_question import retrieve,ordered
    from catalog.services import discovery_inference as inference
    from matched_shelf import verified
    from edition_probe import vectors
    valid(urlsplit(settings.DISCOVERY_INFERENCE_URL).hostname in ("localhost","::1","127.0.0.1"),"local")
    receipt=sys.argv[2]
    prompts=questions(receipt)
    previous=locked(FOLDER/"protocol.json","c41881c32a7e8ccd8dd887710f3ec3f37a4b6f133bb1ecfb144b9b19395b7f02")
    valid(previous["receipt"]==receipt and previous["generation"]==str(g.pk),"protocol")
    seal=freeze(FOLDER/"protocol-v2.json",dict(receipt=receipt,code=signature(),generation=str(g.pk),
        conditions=["raw32","combined","separate"],limit=20,pool=32,semantic_judgments=False))
    actor=get_user_model().objects.get(username="stl-test-reader",is_active=True)
    items,statuses,current=shelf(c.guard)
    allowed={v["edition"]:v for v in items}
    before=meter(c)
    offset=(ROOT/"usage.jsonl").stat().st_size
    results={}
    with Archive(BASE/"artifacts") as store:
        books,ids,_,refresh,isolated=load(c,config,store)
        valid(len(books)==58 and books.keys()==allowed.keys(),"scope")
        def authorize():
            refresh()
            actor.refresh_from_db(fields=["is_active"])
            valid(actor.is_active,"inactive")
        for i,(qid,q) in enumerate(sorted(prompts.items())):
            authorize()
            if i%4==0:
                isolated()
                valid(sample("ranking"),"service")
            def query():
                record={}
                def shared(text):
                    valid(text==q.recall_text and "tokens" not in record,"embedding")
                    start=time.monotonic()
                    vs,record["tokens"]=vectors([(qid,text)],g,c.guard)
                    record["embedding_ms"]=round(1000*(time.monotonic()-start),2)
                    return vs[qid]
                def send(method,path,json):
                    kb=sorted({b["kb"] for b in books.values()})
                    valid(method=="POST" and path=="knowledge-bases/"+kb[0]+"/hybrid-search" and
                          json["knowledge_ids"]==sorted(ids.values()) and json["knowledge_base_ids"]==kb and
                          json["match_count"]==32 and json["query_text"]==q.recall_text and "pool" not in record,
                          "request")
                    c.guard()
                    start=time.monotonic()
                    response=c.session.post(path,json=json).raise_for_status().json()
                    record["http_ms"]=round(1000*(time.monotonic()-start),2)
                    record["pool"]=[r["chunk_metadata"]["Evidence"]["Window"] for r in response["data"]]
                    valid(len(record["pool"])==32,"incomplete")
                    return response
                native=inference.rerank
                def observe(text,docs,**params):
                    valid(text==q.original and len(docs)==32 and "combined" not in record,"scoring")
                    for mode,variant in ([("separate",text),("combined",q.recall_text)] if i%2 else
                                        [("combined",q.recall_text),("separate",text)]):
                        authorize()
                        start=time.monotonic()
                        scores=native(variant,docs,**params)
                        record[mode+"_ms"]=round(1000*(time.monotonic()-start),2)
                        record[mode]=ordered(record["pool"],scores)[:20]
                        if mode=="separate":
                            result=scores
                        authorize()
                    return result
                start=time.monotonic()
                with patch.object(inference,"rerank",observe):
                    rows=retrieve(q,actor,list(books),books,g,authorize,send,shared)
                record["trial_ms"]=round(1000*(time.monotonic()-start),2)
                valid([str(r["id"]) for r in rows]==record["separate"],"integration")
                refs=verified(g,record["pool"],statuses,allowed,c.guard)
                return dict(seal=seal,question=qid,refs=refs,**record)
            handle=key(["two-fields-1",seal,qid])
            r=store.step("hint-rank",handle,query,authorize)
            results[qid]=[handle,key(r)]
            if (i+1)%4==0:
                log(folder,"questions",count=i+1)
            time.sleep(.65)
        current()
        isolated()
    valid(before==meter(c) and not usage(ROOT/"usage.jsonl",offset) and sample("final"),"effects")
    log(folder,"experiment",results=freeze(FOLDER/"results.json",dict(seal=seal,entries=results)))


def score(check,store):
    from readonly import g
    from catalog.services.academic_reading import authorized_volume
    from matched_shelf import verified
    from research_tasks import documents
    from d2_paired_queue import card
    import d2_four
    data=locked(FOLDER/"results.json",sys.argv[2])
    plan=locked(FOLDER/"protocol-v2.json",data["seal"])
    valid(plan["code"]==signature(),"design")
    lock=locked(FOLDER/"questions.lock.json",plan["receipt"])
    qs=questions(plan["receipt"])
    items,statuses,current=shelf(check)
    allowed={v["edition"]:v for v in items}
    valid(qs.keys()==data["entries"].keys(),"questions")
    queue=[]
    records={}
    metrics=defaultdict(list)
    for qid,(handle,stamp) in data["entries"].items():
        current()
        r=store.get(handle)
        valid(key(r)==stamp and r["question"]==qid and r["seal"]==data["seal"] and
              verified(g,r["pool"],statuses,allowed,check)==r["refs"],"moved")
        arms=dict(raw32=r["pool"][:20],combined=r["combined"],separate=r["separate"])
        with patch.object(d2_four,"ARMS",tuple(arms)):
            queue.append(card(dict(arms=arms,refs=r["refs"]),qid,sys.argv[2],
                              {k:v["revision"] for k,v in allowed.items()}))
        records[qid]=(r,arms)
        for mode in ("embedding","http","combined","separate","trial"):
            metrics[mode].append(r[mode+"_ms"])
    review=freeze(FOLDER/"review.json",sorted(queue,key=lambda v:v["assessment"]))
    sampling=locked(FOLDER/"plan.json",lock["plan"])
    valid(sampling["code"]=="a9d151f6b38e1197d5400f0330396b8f4caf17c14d74a297c41f5af99c24d4ec","sampling")
    targets=locked(FOLDER/"origins.json",sampling["answers"])
    pairs=locked(FOLDER/"pairs.json",lock["pairs"])
    valid(targets.keys()==pairs.keys(),"pairs")
    totals=defaultdict(Counter)
    counts=Counter()
    detail={}
    for uid,target in targets.items():
        current()
        qid=pairs[uid]["plain"]
        r,arms=records[qid]
        it=allowed[target["line"]["edition"]]
        book=authorized_volume(it,statuses,check,raw_only=True)
        phrase,=book.verify(target["passage"])
        line,=book.verify(target["line"])
        valid(phrase in line and qs[qid].heading==it["title"].strip(),"cue")
        ids=documents(g,it).filter(vector_ready=True,text__contains=phrase).values_list("pk",flat=True)
        known=verified(g,list(map(str,ids)),statuses,allowed,check)
        counts["contains"]+=any(contains(x,target["passage"]) for x in known.values())
        counts["eligible"]+=any(contains(x,target["passage"]) for x in r["refs"].values())
        counts["tokens"]+=r["tokens"]
        detail[qid]={}
        for name,order in arms.items():
            v=measure(r["refs"],order,target)
            v["edition"]=any(r["refs"][d]["edition"]==it["edition"] for d in order)
            totals[name].update(v)
            detail[qid][name]=v
    current()
    latency={k:quantiles(v) for k,v in metrics.items()}
    stamp=freeze(FOLDER/"score.json",dict(results=sys.argv[2],review=review,detail=detail,
                 counts=counts,totals=totals,latency=latency,human=False))
    print(stamp,review,dict(counts),dict(totals),latency,flush=True)


if __name__=="__main__":
    if sys.argv[1]=="live":
        safe(lambda:run("cue-service",execute))
    elif sys.argv[1]=="score":
        safe(lambda:guarded("cue-coverage",score))

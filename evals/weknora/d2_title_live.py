"""Test the restored, full Standard service alongside A-D using only questions and shared vectors."""
import sys
import time
from d2_title_matrix import FOLDER,fingerprint,vector_key,locked,key,valid
from d2_bound_service import ROOT,BASE,run,safe,freeze,log
from d2_shelf_checks import load,meter
from d2_unseen import shelf


def exercise(c,config,folder,sample):
    from readonly import g
    from theory_jobs import Archive
    from d2_model_probe import usage
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval.edition_search import search
    from catalog.services.discovery_projection import verify_generation_index
    from matched_shelf import verified
    seal,results=sys.argv[1:]
    data=locked(FOLDER/"seal-v2.json",seal)
    valid(data["code"]==fingerprint(c.guard) and data["index"]==verify_generation_index(g) and
          locked(FOLDER/"results.json",results)["seal"]==seal,"preflight")
    qs=locked(FOLDER/"queries.json",data["questions"])
    valid(len(qs)==24,"questions")
    before=meter(c)
    offset=(ROOT/"usage.jsonl").stat().st_size
    user=get_user_model().objects.get(username="stl-test-reader",is_active=True)
    items,statuses,current=shelf(c.guard)
    allowed={i["edition"]:i for i in items}
    with Archive(BASE/"artifacts") as store:
        books,ids,_,refresh,isolated=load(c,config,store)
        valid(books.keys()==allowed.keys(),"scope")
        def authorize():
            refresh()
            user.refresh_from_db(fields=["is_active"])
            valid(user.is_active,"inactive")
        entries={}
        for i,(qid,q) in enumerate(qs.items()):
            if not i%4:
                isolated()
                valid(sample("query"),"service")
            authorize()
            valid(key(["trial-2",q])==qid,"question")
            feature=store.get(vector_key(seal,qid))
            handle=key(["full-service-1",seal,results,qid,key(feature)])
            def query():
                trace=[]
                def request(method,path,json):
                    c.guard()
                    kb=sorted({b["kb"] for b in books.values()})
                    valid(not trace and method=="POST" and path=="knowledge-bases/"+kb[0]+"/hybrid-search"
                          and json["knowledge_base_ids"]==kb and json["knowledge_ids"]==sorted(ids.values())
                          and json["skip_context_enrichment"] and not json["disable_keywords_match"]
                          and not json["disable_vector_match"] and json["query_embedding"]==feature["vector"]
                          and json["match_count"]==20,"experiment")
                    start=time.monotonic()
                    response=c.session.post(path,json=json).raise_for_status().json()
                    trace.append(round((time.monotonic()-start)*1000,2))
                    return response
                start=time.monotonic()
                rows=search(request,user,list(books),books,g,q,authorize,mode="hybrid",vector=feature["vector"])
                elapsed=round((time.monotonic()-start)*1000,2)
                order=[str(r["id"]) for r in rows]
                valid(len(trace)==1 and len(set(order))==len(order)<=20,"wrong_size")
                refs=verified(g,order,statuses,allowed,c.guard)
                return dict(seal=seal,qid=qid,refs=refs,order=order,http=trace[0],elapsed=elapsed)
            value=store.step("title-http",handle,query,authorize)
            entries[qid]=[handle,key(value)]
            if not (i+1)%4:
                log(folder,"queries",through=i+1)
            time.sleep(.35)
        current()
        isolated()
    valid(meter(c)==before and not usage(ROOT/"usage.jsonl",offset) and sample("final"),"usage")
    log(folder,"title_results",stamp=freeze(FOLDER/"live.json",dict(seal=seal,results=results,entries=entries)))


if __name__=="__main__":
    safe(lambda:run("title-live",exercise))

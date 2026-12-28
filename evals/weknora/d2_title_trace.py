"""Post-opening mechanism check. No tuning, search, new model, change to ranks or evaluation labels.

Keep the exact titled shortlist fixed. Replay its original scoring input and
compare the other already-frozen wording on the same candidates. Distinguish
the model ordering, the diversity pass and the final recorded rankings.
"""
from collections import Counter
from pathlib import Path
import time
from urllib.parse import urlsplit

from d2_title_matrix import FOLDER,locked,key,sha,valid,freeze,fingerprint
from d2_discourse_plan import guarded
from d2_unseen import shelf
from d2_unseen_score import contains
from d2_prefix import safe

SCORES="b6c7ad6116cc2150eba88dfcd66670c881d223141cbf84ee7174b4551050ac5a"


def diagnostic(check,store):
    from readonly import g
    from django.conf import settings
    from catalog.services import discovery_projection as dp,discovery_sessions as sessions
    from catalog.services.discovery_context import bounded_parent_contexts
    from catalog.services.discovery_inference import rerank
    from catalog.services.academic_reading import authorized_volume
    from matched_shelf import verified
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    items,access,refresh=shelf(check)
    allowed={v["edition"]:v for v in items}
    uri=urlsplit(settings.DISCOVERY_INFERENCE_URL)
    valid(uri.hostname in ("localhost","127.0.0.1","::1") and inactive() and not resident(check),"local")
    score=locked(FOLDER/"scores.json",SCORES)
    live=locked(FOLDER/"live.json",score["live"])
    data=locked(FOLDER/"seal-v2.json",live["seal"])
    valid(data["code"]==fingerprint(check),"study")
    results=locked(FOLDER/"results.json",live["results"])
    plan=locked(FOLDER/"plan.json",data["plan"])
    origins=locked(FOLDER/"origins.json",plan["answers"])
    pairs=locked(FOLDER/"pairs.json",data["pairs"])
    qs=locked(FOLDER/"queries.json",data["questions"])
    artifact=g.config_snapshot["reranker_artifact"]
    def current():
        refresh()
        valid(dp.active_generation()==g and dp.verify_generation_index(g)==data["index"],"generation")
    stats=Counter()
    details={}
    design=freeze(FOLDER/"diagnosis.json",dict(input=SCORES,code=sha(Path(__file__)),arm="C",
                  candidates="title",intervention="other sealed wording",model=artifact))
    for i,(uid,pair) in enumerate(pairs.items()):
        current()
        qid=pair["title"]
        handle,stamp=results["entries"][qid]
        row=store.get(handle)
        valid(key(row)==stamp and row["query"]==qid,"result")
        origin=origins[uid]
        item=allowed[origin["line"]["edition"]]
        book=authorized_volume(item,access,check,raw_only=True)
        phrase,=book.verify(origin["passage"])
        line,=book.verify(origin["line"])
        valid(phrase in line,"source")
        pool=row["ids"]["W_pool"]
        refs=verified(g,pool,access,allowed,check)
        valid(refs=={k:row["refs"][k] for k in pool},"references")
        raw=dp.validate_discovery_results("passages",[dict(id=k,source_revision=allowed[refs[k]["edition"]]["revision"])
                                              for k in pool],access,filters={})
        by_id={str(r["id"]):r for r in raw}
        candidates=[by_id[k] for k in pool]
        inputs=[str(r.get("text") or r.get("excerpt") or "") for r in candidates]
        contexts=bounded_parent_contexts(candidates,access) if artifact.startswith("stl-native-") else None
        def rank(ids):
            return next((j for j,k in enumerate(ids,1) if contains(refs[k],origin["passage"])),None)
        observed=dict(pool=rank(pool),final=rank(row["arms"]["C"]))
        valid(bool(observed["final"])==score["details"][qid]["C"]["top20"],"scoring")
        for mode in (("title","plain") if i%2 else ("plain","title")):
            q=qs[pair[mode]]
            def execute():
                current()
                r=rerank(q,inputs,top_n=len(inputs),expected_artifact=artifact,window_budget=32,contexts=contexts)
                order=[v["index"] for v in r["results"]]
                valid(len(set(order))==len(order) and set(order)<=set(range(len(pool))),"ranking")
                return dict(order=order,windows=r["windows_executed"])
            r=store.step("frozen-shortlist",key([design,qid,mode,pool,artifact]),execute,current)
            order=r["order"]
            ids=[pool[j] for j in order]+[d for j,d in enumerate(pool) if j not in order]
            diverse=sessions._diverse_prefix([by_id[k] for k in ids],eligible_count=len(order))
            final=[str(v["id"]) for v in diverse]
            observed[mode+"_model"]=rank(ids)
            observed[mode+"_diverse"]=rank(final)
            if mode=="title":
                stats["identical_top20"]+=final[:20]==row["arms"]["C"]
                stats["identical_target"]+=rank(final[:20])==observed["final"]
            stats[mode+"_windows"]+=r["windows"]
            time.sleep(.4)
        details[uid]=observed
        for phase,k in observed.items():
            for limit in (1,3,20,32):
                stats[phase+"_"+str(limit)]+=k is not None and k<=limit
        if not (i+1)%4:
            print("compared",i+1,flush=True)
            time.sleep(1)
    current()
    print("trace",freeze(FOLDER/"trace.json",dict(input=design,stats=stats,details=details)),
          dict(stats),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("title-diagnostic",diagnostic))

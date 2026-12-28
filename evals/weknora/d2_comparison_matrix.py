"""Eighth study. No origin imports while ranking. One vector per query reused by all arms."""
import sys
import time
from unittest.mock import patch

from d2_comparison_sample import ST,BASE,FOLDER,desk,shelf,safe,key,sha,locked,freeze,valid
from d2_comparison_questions import PLAN
from d2_bound_service import ROOT,log,run
from d2_shelf_checks import load,meter
from d2_return_matrix import fingerprint as prior
import d2_title_matrix as matrix

LOCK = "9589d1b3127e894c11a7bb868014926d3147194b83620342b2ffa44934c1ca40"
ARMS = ("A","B","C","D","D2","HTTP","STLrank")
POLICY = dict(scope=58,units=24,arms=ARMS,baseline="A B C D D2 frozen",
              request="one Standard hybrid top32 per question, one existing local rerank, no extra embedding",
              original="preserve all 32, score top 20 in both orders",
              context="STLrank first three and up to three separate reading slots vs six, old return control",
              extra="slots for first aspect, second aspect, then an unconfirmed limitation cue",
              measure="both exact spans separately and together at 1,3,6,20. Full lines separately and together.",
              groups=["all","within","across","no8"],retain="all, 8-char overlap on either sentence",
              note="known source recovery only, no truth, completeness or relevance labels")


def fingerprint(check):
    code = ST/"api/catalog/services/retrieval"
    path = ST/"evals/weknora"
    files = [path/("d2_comparison_"+s+".py") for s in ("sample","questions","matrix","score")]
    files.extend(code/(name+".py") for name in ("comparison_reading","edition_comparison",
                                               "edition_question","edition_search","argument_return"))
    files.extend([code.parent/"academic_notebook.py",code.parent/"academic_links.py",
                  path/"d2_return_packet.py",path/"d2_paired_queue.py",path/"d2_return_diagnostic.py"])
    return key([prior(check),LOCK,PLAN,POLICY,[sha(p) for p in files]])


def protocol(check,seal,results):
    from readonly import g
    from catalog.services.discovery_projection import verify_generation_index
    from catalog.services.retrieval.comparison_reading import Comparison
    data = locked(FOLDER/"seal-v2.json",seal)
    summary = locked(FOLDER/"results.json",results)
    lock = locked(FOLDER/"questions.lock.json",LOCK)
    valid(data["index"]==verify_generation_index(g) and data["code"]==fingerprint(check) and
          data["lock"]==LOCK and data["plan"]==lock["plan"]==PLAN and data["pairs"]==lock["pairs"]
          and data["questions"]==lock["questions"] and summary["seal"]==seal,"protocol_changed")
    qs = locked(FOLDER/"queries.json",lock["questions"])
    fields = locked(FOLDER/"focus.json",lock["focus"])
    valid(len(qs)==24 and fields.keys()==qs.keys()==summary["entries"].keys(),"missing_query")
    prompts = {k:Comparison(v["word"],*v["questions"]) for k,v in fields.items()}
    valid(all(qs[k]==v.original and key(["trial-2",qs[k]])==k for k,v in prompts.items()),"question")
    return data,summary["entries"],prompts


def live(c,config,folder,sample):
    from urllib.parse import urlsplit
    from readonly import g
    from theory_jobs import Archive
    from django.contrib.auth import get_user_model
    from django.conf import settings
    from catalog.services import discovery_inference as inf
    from catalog.services.retrieval.edition_comparison import retrieve
    from d2_model_probe import usage
    from matched_shelf import verified
    valid(urlsplit(settings.DISCOVERY_INFERENCE_URL).hostname in ("localhost","::1","127.0.0.1"),"not_local")
    seal,results = sys.argv[1:]
    data,_,questions = protocol(c.guard,seal,results)
    items,statuses,current = shelf(c.guard)
    allowed = {v["edition"]:v for v in items}
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    before = meter(c)
    offset = (ROOT/"usage.jsonl").stat().st_size
    records = {}
    with Archive(BASE/"artifacts") as store:
        books,ids,_,refresh,isolated = load(c,config,store)
        valid(books.keys()==allowed.keys() and len(books)==58,"catalog")
        kb = sorted({b["kb"] for b in books.values()})
        def authorize():
            refresh()
            user.refresh_from_db(fields=["is_active"])
            valid(user.is_active,"revoked")
        for i,(qid,prompt) in enumerate(questions.items(),1):
            authorize()
            if (i-1)%4==0:
                isolated()
                valid(sample("reading"),"service")
            vector = store.get(matrix.vector_key(seal,qid))
            handle = key(["comparison-live-1",seal,results,qid,key(vector)])
            def exercise():
                trace = {}
                def encode(text):
                    valid(prompt.original==text and "shared" not in trace,"extra_vector")
                    trace["shared"] = key(vector)
                    return vector["vector"]
                def send(method,path,json):
                    valid("pool" not in trace and method=="POST" and path=="knowledge-bases/"+kb[0]+"/hybrid-search"
                          and json["knowledge_ids"]==sorted(ids.values()) and json["knowledge_base_ids"]==kb and
                          json["match_count"]==32 and json["query_text"]==prompt.original and
                          json["skip_context_enrichment"] and not json["disable_keywords_match"] and
                          not json["disable_vector_match"] and json["query_embedding"]==vector["vector"],"request")
                    c.guard()
                    start = time.monotonic()
                    reply = c.session.post(path,json=json).raise_for_status().json()
                    trace["http_ms"] = round((time.monotonic()-start)*1000,2)
                    trace["pool"] = [r["chunk_metadata"]["Evidence"]["Window"] for r in reply["data"]]
                    return reply
                rerank = inf.rerank
                def observe(text,docs,**kw):
                    valid("model_ms" not in trace and text==prompt.original and
                          len(docs)==len(trace["pool"]) and 0<len(docs)<=32 and kw["window_budget"]==32,
                          "extra_inference")
                    c.guard()
                    start = time.monotonic()
                    result = rerank(text,docs,**kw)
                    trace["model_ms"] = round((time.monotonic()-start)*1000,2)
                    trace["windows"] = result["windows_executed"]
                    return result
                with patch.object(inf,"rerank",observe):
                    out = retrieve(prompt,user,sorted(books),books,g,authorize,send,encode,c.guard)
                valid(trace["shared"]==key(vector) and sorted(trace["pool"])==sorted(out["order"]) and
                      [str(v["id"]) for v in out["rows"]]==out["order"][:20] and
                      bool(out["order"])==("model_ms" in trace),"unprotected")
                refs = verified(g,trace["pool"],statuses,allowed,c.guard)
                extra = dict(out["supplement"])
                notes = extra.pop("notes")
                valid(not notes.graph.collection(kind="reading_lead"),"unreviewed")
                return dict(seal=seal,query=qid,order=out["order"],profile=out["profile"],refs=refs,
                            extra=extra,blocks=notes.dependency_map(),**trace)
            rec = store.step("comparison-live",handle,exercise,authorize)
            valid(rec["query"]==qid and rec["seal"]==seal,"changed")
            records[qid] = [handle,key(rec)]
            if i%4==0:
                log(folder,"queries",through=i)
                print("online",i,flush=True)
                time.sleep(1)
        current()
        isolated()
    valid(meter(c)==before and not usage(ROOT/"usage.jsonl",offset) and sample("final") and
          data["code"]==fingerprint(c.guard),"effects")
    receipt = freeze(FOLDER/"live.json",dict(seal=seal,results=results,entries=records))
    log(folder,"comparison",stamp=receipt)
    print("live",receipt,flush=True)


def main():
    desk.verify_directory(FOLDER)
    lock = locked(FOLDER/"questions.lock.json",LOCK)
    valid(lock["plan"]==PLAN and lock["code"]==sha(ST/"evals/weknora/d2_comparison_questions.py"),
          "unrecognized questions")
    freeze(FOLDER/"policy.json",POLICY)
    if len(sys.argv)==1:
        with patch.object(sys,"argv",[sys.argv[0],LOCK]),patch.multiple(matrix,FOLDER=FOLDER,
                                                                        fingerprint=fingerprint):
            matrix.run()
    else:
        seal,results = sys.argv[1:]
        valid(locked(FOLDER/"seal-v2.json",seal)["lock"]==LOCK and
              locked(FOLDER/"results.json",results)["seal"]==seal,"wrong_trial")
        run("comparison-live",live)


if __name__=="__main__":
    safe(main)

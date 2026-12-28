"""Seal independent supplementary readings and a blinded pool before loading any target."""
from collections import Counter
from functools import lru_cache
import sys
import time
from unittest.mock import patch

import d2_four
from d2_return_matrix import FOLDER, key, locked, fingerprint, valid, LOCK, POLICY, freeze, safe
from d2_return_sample import shelf, guarded
from d2_paired_queue import card


def inputs(check, online):
    from readonly import g
    from catalog.services.discovery_projection import verify_generation_index
    http = locked(FOLDER/"live.json",online)
    data = locked(FOLDER/"seal-v2.json",http["seal"])
    valid(data["code"]==fingerprint(check) and data["lock"]==LOCK and
          data["index"]==verify_generation_index(g),"wrong_build")
    entries = locked(FOLDER/"results.json",http["results"])
    queries = locked(FOLDER/"queries.json",data["questions"])
    valid(len(queries)==24 and queries.keys()==entries["entries"].keys()==http["entries"].keys()
          and entries["seal"]==http["seal"], "coverage")
    return data,http,entries["entries"],queries


def combined(store, qid, http, results):
    def read(pair):
        handle, stamp = pair
        r = store.get(handle)
        valid(key(r)==stamp and r["seal"]==http["seal"],"changed_arm")
        return r
    row = read(results[qid])
    remote = read(http["entries"][qid])
    valid(qid==row["query"]==remote["qid"],"question_mismatch")
    for doc,ref in remote["refs"].items():
        valid(row["refs"].setdefault(doc,ref)==ref,"citation_mismatch")
    row["arms"].update(D2=row["deep"],HTTP=remote["order"])
    valid(set(row["arms"])==set(POLICY["arms"]),"missing_arm")
    return row,remote


def project(check,store):
    from readonly import g
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import argument_return as ar
    from catalog.services.academic_reading import authorized_volume
    from matched_shelf import verified
    from reading.academic_reference import research_reference
    online, = sys.argv[1:]
    data,http,entries,queries = inputs(check,online)
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    items,statuses,current = shelf(check)
    allowed = {v["edition"]:v for v in items}
    revisions = {k:v["revision"] for k,v in allowed.items()}
    seal = key([online,data["code"],data["questions"]])
    result,queue = {}, []
    for i,(qid,query) in enumerate(queries.items(),1):
        current()
        user.refresh_from_db(fields=["is_active"])
        valid(user.is_active and key(["trial-2",query])==qid,"access")
        row,remote = combined(store,qid,http,entries)
        ids = set().union(*row["arms"].values())
        valid(verified(g,sorted(ids),statuses,allowed,check)=={k:row["refs"][k] for k in ids},"wrong_refs")
        handle = key(["return-1",seal,qid])
        def compute():
            # Share exactly one collection pass, including no-result rows. No origin file is read.
            started = time.monotonic()
            words = ar.quoted_terms(query)
            valid(words and query.startswith("关于“"+words[0]+"”"), "missing_form")
            found = ar.collect(user,query,check,editions=sorted(allowed),explicit=[words[0]])
            scan = round((time.monotonic()-started)*1000,2)
            @lru_cache(maxsize=3)
            def book(ed):
                return authorized_volume(allowed[ed],statuses,check,raw_only=True)
            review, cache, times = {},{},{}
            for arm in POLICY["arms"]:
                top = tuple(row["arms"][arm][:3])
                if top not in cache:
                    t = time.monotonic()
                    rows = ar.expand(user,found,[row["refs"][k] for k in top],check,
                                     open_book=lambda item,*_:book(item["edition"]))
                    times[arm] = round((time.monotonic()-t)*1000,2)
                    for r in rows:
                        line = r["line"]
                        reader = research_reference(user,book(line["edition"]),line)
                        valid(reader["proof"]==line["id"] and not r["publication_eligible"],"bad_reader")
                    cache[top]=rows
                review[arm]=cache[top]
            book.cache_clear()
            return dict(seal=seal,query=qid,extra=review,scan=scan,expand=times,
                        pages=found["pages"],matches=len(found["rows"]))
        view = store.step("return-context",handle,compute,current)
        valid(view["seal"]==seal and view["query"]==qid, "wrong_trial")
        result[qid]=[handle,key(view)]
        with patch.object(d2_four,"ARMS",tuple(POLICY["arms"])):
            masked = card(row,qid,seal,revisions)
        more = {r["line"]["id"]:r["line"] for rows in view["extra"].values() for r in rows}
        masked["contexts"] = [dict(line=more[k], role=None, speaker=None, related=None, qualified=None)
                              for k in sorted(more,key=lambda k:key([seal,qid,k]))]
        queue.append(masked)
        if not i%4:
            print("verified",i,flush=True)
            time.sleep(.5)
    current()
    valid(data["code"]==fingerprint(check),"changed_code")
    report=dict(online=online,seal=seal,entries=result,queue=freeze(FOLDER/"review.json",queue))
    print("sealed",freeze(FOLDER/"supplement.json",report))


if __name__=="__main__":
    safe(lambda:guarded("return-context",project))

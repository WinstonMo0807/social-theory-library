"""Internal service recovery test. Read the existing test reader's visibility; no login or mutations."""
import os
import time
from collections import Counter

from d2_exam import freeze
from d2_inventory import BASE, TrialGuard, SHA, SHELF, read_locked
from deep_read import desk


def run(check):
    from readonly import g
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval.academic_exact import live_scope,literal_batch
    from catalog.services.academic_reading import ensure
    from research_tasks import check_scope
    from theory_jobs import Archive
    shelf=read_locked(SHELF,SHA)
    items=shelf["items"]
    editions=[i["edition"] for i in items]
    ensure(len(editions)==58 and str(g.pk)==shelf["generation"],"shelf")
    plan=read_locked("study-v1.json","a4bda37d86439b3ef1262c785d210cc259d3bc918d672f08bcb3008ca19c003d")
    queries=read_locked("location-v1.json",plan["location"])
    member=get_user_model().objects.only("pk","is_active","is_staff").get(username="stl-test-reader")
    ensure(member.is_active and not member.is_staff,"missing_reader")
    def guard():
        check()
        if desk.request(BASE)!="release":
            raise InterruptedError("operator")
    _,access,allowed=live_scope(member,editions)
    ensure(sorted(i["scope"] for i in allowed)==sorted(i["scope"] for i in items),"scope")
    def current():
        guard()
        check_scope(g,access,items)
    current()
    _,_,public=live_scope(None,None)
    restricted=next(i for i in items if i["edition"] not in {v["edition"] for v in public})
    try:
        literal_batch(None,queries,guard,editions=[public[0]["edition"],restricted["edition"]])
    except ValueError as exc:
        ensure(str(exc)=="scope_unavailable","wrong_denial")
    else:
        raise AssertionError("guest_scope")
    lock=read_locked("keyword-v1-locked.json","252cdef289d699cf6fc415e42970a49afec0490825ca08787971c6a837886363")
    ensure(lock["queries"]==plan["location"],"mismatched_control")
    cursor=None
    keys=[]
    hits={k:[] for k in queries}
    done=[]
    with Archive(BASE/"artifacts") as store:
        from catalog.services.academic_reading import digest
        while True:
            current()
            key=digest(["exact-service-v1",SHA,plan["location"],cursor])
            def read():
                return literal_batch(member,queries,guard,editions=editions,batch_size=2,cursor=cursor)
            chunk=store.step("literal-batch",key,read,current)
            keys.append(key)
            for match in chunk["hits"]:
                hits[match["query"]].append(match["proof"])
            done.extend(x["edition"] for x in chunk["finished"])
            ensure(chunk["processed"]==len(done) and len(done)<=58,"skipped_edition")
            cursor=chunk["cursor"]
            if chunk["complete"]:
                break
            ensure(cursor and len(keys)<60,"no_progress")
            time.sleep(.1)
        ensure(cursor is None and sorted(done)==sorted(editions),"unfinished")
        current()
        seal=freeze(BASE/"literal-service-v1.json",dict(batches=keys,hits=hits,queries=plan["location"]))
        expected=read_locked("location-key-v1.json",plan["references"])
        passed=sum(v==[expected[k]] for k,v in hits.items())
        pair=editions[:2]
        pair_run=literal_batch(member,queries,guard,editions=pair,batch_size=2)
        pair_refs=[x["proof"] for x in pair_run["hits"]]
        ensure(pair_run["complete"] and len(pair_refs)==2 and
               {r["edition"] for r in pair_refs}==set(pair),"pair")
        current()
        result=dict(seal=seal,exact=passed,books=len(done),batches=len(keys),
            guest_visible=len(public),mixed_pair_denied=True,reader_pair=len(pair_refs))
        freeze(BASE/"literal-service-v1-result.json",result)
        print(result)


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"literal-service") as guard:
        run(guard.check)

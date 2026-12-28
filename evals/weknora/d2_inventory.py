"""Independent exhaustive literal control. Candidate phase cannot see gold addresses."""
from hashlib import sha256
import json
import os

from deep_read import BASE, SHA, SHELF
from d2_exam import freeze, fingerprint
from pressure_guard import TrialGuard


def read_locked(filename, expected):
    raw=(BASE/filename).read_bytes()
    if sha256(raw).hexdigest()!=expected:
        raise ValueError("changed study")
    return json.loads(raw)


def collect(items, generation, statuses, queries, guard):
    from theory_jobs import Archive
    from research_tasks import check_scope
    from catalog.services.academic_reading import authorized_volume,literal_inventory
    def scope():
        guard()
        check_scope(generation,statuses,items)
    scope()
    hits={k:[] for k in queries}
    receipts=[]
    with Archive(BASE/"artifacts") as store:
        for item in items:
            book=authorized_volume(item,statuses,guard)
            key=fingerprint(["physical-exact-v1",book.snapshot,queries])
            found=store.step("inventory",key,lambda:literal_inventory(book,queries,guard),scope)
            if set(found)!=set(queries):
                raise ValueError("missing_questions")
            for k,refs in found.items():
                for proof in refs:
                    if "".join(book.verify(proof))!=queries[k]:
                        raise ValueError("mismatch")
                hits[k].extend(refs)
            receipts.append(key)
            scope()
        run=dict(scope=SHA,mode="literal_inventory",queries=fingerprint(queries),receipts=receipts,hits=hits)
        key=fingerprint(run)
        store.put(key,run)
        return key,run


def run(guard):
    from readonly import g
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.academic_reading import ensure
    from research_tasks import check_scope
    raw=SHELF.read_bytes()
    shelf=json.loads(raw)
    ensure(sha256(raw).hexdigest()==SHA and str(g.pk)==shelf["generation"],"changed_scope")
    items=shelf["items"]
    status=viewer_access_statuses(authenticated=True)
    plan=read_locked("study-v1.json","a4bda37d86439b3ef1262c785d210cc259d3bc918d672f08bcb3008ca19c003d")
    queries=read_locked("location-v1.json",plan["location"])
    ensure(len(queries)==len(items)==58 and plan["scope"]==SHA,"changed_study")
    key,run=collect(items,g,status,queries,guard)
    lock=freeze(BASE/"inventory-v1-seal.json",dict(scope=SHA,receipt=key))
    check_scope(g,status,items)
    targets=read_locked("location-key-v1.json",plan["references"])
    ensure(targets.keys()==queries.keys(),"unpaired_questions")
    hits=run["hits"]
    result=dict(questions=len(queries),editions=len(items),located=sum(targets[k] in hits[k] for k in targets),
        occurrences=sum(map(len,hits.values())),ambiguous=sum(len(v)>1 for v in hits.values()),seal=lock,
        stream="literal_only")
    freeze(BASE/"inventory-v1-result.json",result)
    print(result)


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"d2-literal") as g:
        run(g.check)


def granularity(guard):
    """Inspect scoreability only after both candidate lists are committed."""
    from readonly import g
    from research_tasks import check_scope,documents,locations
    from catalog.services.academic_reading import ensure
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.discovery_projection import validate_discovery_results
    from collections import Counter
    summary=json.loads((BASE/"keyword-v1-summary.json").read_bytes())
    run=read_locked("keyword-v1-locked.json",summary["seal"])
    items=read_locked(SHELF,SHA)["items"]
    allowed={x["edition"]:x for x in items}
    status=viewer_access_statuses(authenticated=True)
    plan=read_locked("study-v1.json","a4bda37d86439b3ef1262c785d210cc259d3bc918d672f08bcb3008ca19c003d")
    keys=read_locked("location-key-v1.json",plan["references"])
    questions=read_locked("location-v1.json",plan["location"])
    check_scope(g,status,items)
    table=Counter()
    for key,target in keys.items():
        guard()
        part,=target["segments"]
        def covers(seg):
            return seg["page_number"]==part["page_number"] and seg["start"]<=part["start"]<part["end"]<=seg["end"]
        records=run["results"][key]["records"]
        hit=any(loc["edition"]==target["edition"] and loc["revision"]==target["rev"] and
                any(map(covers,loc["segments"])) for loc in records)
        item=allowed[target["edition"]]
        docs=documents(g,item).filter(text__contains=questions[key])
        candidates=[dict(id=str(k),source_revision=item["revision"]) for k in docs.values_list("pk",flat=True)]
        resolved=validate_discovery_results("passages",candidates,status) if candidates else []
        ensure(len(resolved)==len(candidates),"missing_result")
        bound=any(any(map(covers,loc["segments"])) for row,loc in locations(resolved,status,allowed))
        table[("hit" if hit else "miss")+("_contained" if bound else "_no_literal_projection")]+=1
    check_scope(g,status,items)
    freeze(BASE/"projection-v1.json",dict(table))
    print(dict(table))

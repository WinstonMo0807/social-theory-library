"""Post-unseal stage attribution. Restrict the counterfactual to known authorized IDs."""
from collections import Counter
import json
import os
import time

from d2_exam import freeze
from d2_inventory import BASE, TrialGuard, SHELF, SHA, read_locked


def run(check):
    from readonly import g
    from research_tasks import check_scope,documents,locations,address
    from catalog.services.academic_reading import ensure
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services import discovery_projection as dp
    plan=read_locked("study-v1.json","a4bda37d86439b3ef1262c785d210cc259d3bc918d672f08bcb3008ca19c003d")
    run=read_locked("keyword-v1-locked.json","252cdef289d699cf6fc415e42970a49afec0490825ca08787971c6a837886363")
    items=read_locked(SHELF,SHA)["items"]
    allowed={x["edition"]:x for x in items}
    status=viewer_access_statuses(authenticated=True)
    keys=read_locked("location-key-v1.json",plan["references"])
    questions=read_locked("location-v1.json",plan["location"])
    check_scope(g,status,items)
    idx=dp.verify_generation_index(g)
    scopes=dp.current_scopes("passages",status,{},allow_deferred=True)
    ensure(set(scopes)=={i["scope"] for i in items} and len(keys)==len(questions)==58,"scope")
    filters=['channel = "passages"',f'access_status IN {json.dumps(list(status))}',
             f'scope_token IN {json.dumps(scopes)}']
    def probe(q,ids=None,limit=100):
        guard=list(filters)
        fields=["id","source_revision"]
        if ids:
            guard.append("id IN "+json.dumps(sorted(ids)))
            fields.append("normalized_text")
        check()
        data=dp.meili("POST",f"/indexes/{g.uid}/search",
                      dict(q=q,limit=limit,filter=guard,attributesToRetrieve=fields,
                           attributesToSearchOn=["normalized_text"],showRankingScoreDetails=True))
        time.sleep(.09)
        return data["hits"]
    evidence={}
    for key,target in keys.items():
        check()
        part,=target["segments"]
        def covers(loc):
            return (loc["edition"]==target["edition"] and loc["revision"]==target["rev"]
                and any(s["page_number"]==part["page_number"] and s["start"]<=part["start"]
                    and s["end"]>=part["end"] for s in loc["segments"]))
        if any(map(covers,run["results"][key]["records"])):
            continue
        check_scope(g,status,items)
        q=questions[key]
        item=allowed[target["edition"]]
        local={str(pk):norm for pk,norm in documents(g,item).filter(text__contains=q)
               .values_list("pk","normalized_text")}
        rows=dp.validate_discovery_results("passages",[dict(id=k,source_revision=item["revision"])
                                                for k in local],status)
        ids={str(row["id"]) for row,loc in locations(rows,status,allowed) if covers(address(loc))}
        ensure(ids and ids<=local.keys(),"missing_doc")
        present=probe("",ids)
        current=[r for r in present if r["source_revision"]==item["revision"] and
                 r["normalized_text"]==local[r["id"]]]
        has_raw=any(q in r["normalized_text"] for r in current)
        raw=probe(q)
        direct=probe(q,ids)
        if not current:
            stage="index_absent_or_stale"
        elif any(r["id"] in ids for r in raw):
            stage="raw_hit_replay"
        elif not direct:
            stage="engine_no_match"
        else:
            stage="outside_top100"
        evidence[key]=dict(stage=stage,current=bool(current),literal_present=has_raw,raw_count=len(raw),
                           restricted_count=len(direct))
    check_scope(g,status,items)
    ensure(dp.verify_generation_index(g)==idx and len(evidence)==11,"scope_drift")
    digest=freeze(BASE/"miss-stages-v1.json",evidence)
    print(dict(sha=digest,stages=dict(Counter((r["stage"],r["literal_present"]) for r in evidence.values()))))


if __name__=="__main__":
    os.umask(0o077)
    with TrialGuard(BASE,"keyword-stage-attribution") as guard:
        run(guard.check)

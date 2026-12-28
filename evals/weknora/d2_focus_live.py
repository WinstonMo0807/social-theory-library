"""Online integration only. One existing library scope, no indexing or model calls."""
import json
import time

from d2_console import ROOT, check, log


def verify(client,folder,g,scopes,added,guard,sample):
    from edition_probe import prepare, select, validate_refs, wk_results, summarize
    sources,bindings=prepare(g,scopes,added)
    check(len(sources)==len(bindings)==628 and client.kb==added["kb"],"scope")
    probes=select(sources)
    check(len(probes)==20,"controls")
    usage=ROOT/"usage.jsonl"
    api=ROOT/"logs/api.log"
    start=api.stat().st_size
    offset=usage.stat().st_size
    rows=[]
    # A mechanical broad-filter test, without any target or relevance grade.
    stress="我们 他们 可以 一些 这个 一个 因为 社会 中国 这样 这些 关系 所以 这种 认为 人们 如果 对于 问题 什么"
    for i,(target,q) in enumerate([*probes,(None,stress)]):
        guard()
        t=time.monotonic()
        data=client.request("POST",f"knowledge-bases/{client.kb}/hybrid-search",
             json=dict(query_text=q,knowledge_ids=list(bindings),match_count=20,disable_vector_match=True))
        ms=round((time.monotonic()-t)*1000,2)
        refs=wk_results(data,bindings)
        check(refs is not None and len(refs)<=20,"missing_reply")
        validate_refs(refs,sources)
        ids=[v["id"] for v in refs]
        row=dict(ordinal=i,ms=ms,verified=len(ids),route="wk_keyword" if target else "broad",
                 rank=ids.index(target)+1 if target in ids else 0,status="ok" if ids else "empty")
        if target:
            rows.append(row)
        else:
            check(ids,"empty_control")
        with (folder/"keyword.jsonl").open("a") as f:
            print(json.dumps(row),file=f)
        if i%4==3 or not target:
            check(sample("focus_read") and usage.stat().st_size==offset,"service_changed")
            check(prepare(g,scopes,added)[0]==sources,"revision")
        time.sleep(.4)
    pools=[]
    with api.open("rb") as f:
        f.seek(start)
        for line in f:
            if b"STL_POOL_V1 " in line:
                fields=line.split(b"STL_POOL_V1 ",1)[1].split()
                check(len(fields)==5 and all(v.isdigit() for v in fields),"unexpected_log")
                pools.append(int(fields[1]))
    log(folder,"keyword_control",summary=summarize(rows),broad=len(ids),pools=pools,model_calls=0)
    check(len(pools)==21 and max(pools)<=1500,"missing_pool")

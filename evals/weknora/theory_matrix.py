"""Run a matched, isolated D arm. Never patch request handling outside this process."""
from time import monotonic
from unittest.mock import patch

from catalog.services import discovery_projection as dp
from catalog.services.retrieval.research_review import live_proofs
from catalog.services.retrieval.budget import RequestBudget
from catalog.services.retrieval.weknora import require
from matched_shelf import compare, ranked
from research_tasks import check_scope, locations, address


def trial(query, generation, items, statuses, request, guard, graph, vector, reverse):
    allowed = {v["edition"]:v for v in items}
    current = {k:v["revision"] for k,v in allowed.items()}
    scopes = {v["scope"] for v in items}
    require(current==graph.scope)
    result=compare(query,generation,items,statuses,request,guard,vector=vector,reverse=reverse)
    ids,refs,times = result["ids"],result["refs"],result["times"]
    guard()
    start=monotonic()
    leads=graph.candidates(query,current)
    times["walk"]=round((monotonic()-start)*1000,2)
    cards={r["key"]:graph.cards[r["key"]] for r in leads}
    proofs=live_proofs(cards,current,statuses)
    require(proofs.keys()==cards.keys() and all(proofs[k]["exact"]==v["exact"] for k,v in cards.items()))
    by_doc={v["doc"]:v for v in cards.values()}
    nominations=[dict(id=k,source_revision=v["source_revision"]) for k,v in by_doc.items()]
    rows=dp.validate_discovery_results("passages",nominations,statuses) if nominations else []
    checked={}
    for row,loc in locations(rows,statuses,allowed):
        require(address(loc)==by_doc[row["id"]]["ref"])
        checked[row["id"]]=row
    require(checked.keys()==by_doc.keys())
    times["graph_with_proofs"]=round((monotonic()-start)*1000,2)
    result["leads"]=leads
    novel=checked.keys()-set(ids["W_pool"])
    if not novel:
        ids["D_pool"],ids["D"]=ids["W_pool"],ids["W"]
        result["warnings"]["D"]=result["warnings"]["W"]
        times["D"]=None
    else:
        admit=RequestBudget.passages

        def inject(budget,primary,auxiliary,limit,rerank_limit):
            require(not auxiliary and rerank_limit==32)
            return admit(budget,primary,[checked[k] for k in by_doc],limit,rerank_limit)

        with patch.object(RequestBudget,"passages",inject):
            out=ranked(query,generation,{},statuses,scopes,allowed,refs,None,ids,guard)
        times["D"]=out["ms"]
        ids["D_pool"],ids["D"]=out["pool"],out["top"]
        result["warnings"]["D"]=out["warnings"]
        refs.update(out["refs"])
    result["entered"]=sorted(set(ids["D_pool"])-set(ids["W_pool"]))
    result["displaced"]=sorted(set(ids["W_pool"])-set(ids["D_pool"]))
    require(len(ids["D_pool"])<=32 and len(result["entered"])<=8 and set(result["entered"])<=novel)
    result["arms"]={k:ids[m][:20] for k,m in zip("ABCD",("S","native","W","D"))}
    require(all(set(branch)<=refs.keys() for branch in result["arms"].values()))
    guard()
    check_scope(generation,statuses,items)
    return result

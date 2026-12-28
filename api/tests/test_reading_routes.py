from copy import deepcopy

import pytest

from catalog.services.retrieval import route_search as rs, route_documents as docs, reading_routes as routes
from catalog.services.retrieval.budget import RequestBudget
from .test_academic_reading import volume,guard
from .test_excerpt_windows import locate


def seed():
    book=volume("制度安排与权威归属需要分别说明。")
    proof=book.evidence([(1,0,10)])
    path=dict(unit="u",source=proof,deps=["u","book","input","before"])
    return routes.compile_volume(book,[path],{"w1":locate(book,(1,0,10))},"g",guard)


def setup():
    local=seed()
    pid,=local["positions"]
    remote=dict(version=routes.VERSION,edition="other",revision="v2",generation="g",
                documents={"w2":dict(anchor="a2",edition="other",asset="f2",revision="r2")},
                positions={"line":dict(windows=["w2"],whole=["w2"],words=list(routes.tokens("权威归属与正当性")),
                                  proof=dict(work="w",id="line",edition="other",rev="r2",asset="f2",
                                             revision="v2",segments=[dict(page_id="page2")]))},
                paths=[dict(unit="u",origin=pid,end="line",origin_edition="e",edge="cross",
                            deps=["u","cross","word","target"])])
    return pid,local,remote


def guide(parts,withdrawn=()):
    return rs.ReadingGuide(lambda scope:iter(parts),{v["edition"]:v["revision"] for v in parts},
                           "g",guard,withdrawn=withdrawn)


def test_current_endpoints_only_and_no_machine_rewrite_of_raw_text():
    pid,local,remote=setup()
    full=guide([local,remote])
    hit,=full.suggest("正当性",full.scope,"g")
    assert hit.document=="w2" and hit.via==pid and hit.link=="cross"
    assert full.suggest("",full.scope,"g",selected=pid)[0].mode=="linked_reading"
    assert full.suggest("“正当性”",full.scope,"g")==[]
    assert not full.suggest("未出现的归因",full.scope,"g")
    for parts in ([local],[remote]):
        scoped=guide(parts)
        assert not scoped.suggest("正当性",scoped.scope,"g")
        assert "w2" not in scoped.documents
    assert "words" in local["positions"][pid] and "statement" not in local["positions"][pid]
    for bad_scope in ({},{"e":"ed-v"},{"e":"ed-v","other":"past"}):
        with pytest.raises(ValueError):
            full.suggest("正当性",bad_scope,"g")
    with pytest.raises(ValueError):
        full.suggest("",full.scope,"g",selected="not_approved")
    with pytest.raises(ValueError):
        full.suggest("正当性",full.scope,"next")
    with pytest.raises(ValueError):
        guide([local,local,remote])


@pytest.mark.parametrize("removed",["u","book","input","before","word","cross","target",
                                    "w1","w2","a2","page2","r2","v2","g"])
def test_removed_source_or_relation_invalidates_only_its_own_paths(removed):
    pid,local,remote=setup()
    view=guide([local,remote],[removed])
    assert not view.suggest("正当性",view.scope,"g")
    if removed in ("cross","target","word","page2","w2","a2","r2","v2"):
        assert pid in view.positions
    assert "line" in guide([local,remote]).positions


def test_another_reading_of_same_excerpt_is_not_another_authorization():
    pid,local,remote=setup()
    entry=dict(local["paths"][0],unit="second",deps=["second","input2"])
    local["paths"].append(entry)
    scoped=guide([local,remote],["u"])
    assert pid in scoped.positions and "line" not in scoped.positions
    assert "line" in guide([local,remote],["second"]).positions


def test_wrong_edition_and_substituted_window_are_rejected():
    _,local,remote=setup()
    switched=deepcopy(remote)
    switched["documents"]["w2"]["asset"]="other_asset"
    with pytest.raises(ValueError):
        guide([local,switched])
    with pytest.raises(ValueError):
        rs.ReadingGuide(lambda _:iter([local,remote]),{"e":"ed-v"},"g",guard)


def row(i,text="非相关原文",**ranks):
    return dict(id=str(i),text=text,source_revision="s",family_ranks=ranks)


def test_passage_trade_saves_originals_and_obeys_scoped_budget():
    query="制度安排与权威"
    base=[row(i,lexical=i+1) for i in range(130)]
    base[9]=row(9,"局部信息",dense=2)
    base[22]=row(22,"制度安排",dense=31)
    base[31]=row(31,"权威",dense=8)
    lead=row(1000,"制度安排的变化")
    others=[row(1001,"权威"),row(1002,"另一个题目")]
    original=deepcopy(base)
    ranked,trade=rs.compete(query,base,[lead,*others],limit=32)
    assert ranked[:8]==base[:8] and ranked[9]==base[9] and ranked[31]==base[31]
    assert {r["id"] for r in ranked}=={r["id"] for r in [*base,lead]}
    assert [c["displaced"] for c in trade]==["30"] and trade[0]["new"]
    assert base==original
    budget=RequestBudget({})
    submitted,changes=docs.admit(query,base,[lead,*others],budget,RequestBudget.passages,limit=120,rerank_limit=32)
    assert submitted[:32]==ranked[:32] and changes==trade
    assert len(submitted)==len(budget.state["evidence"])==120 and len(budget.state["auxiliary"])==1
    with pytest.raises(ValueError):
        docs.admit(query,base,[lead],budget,RequestBudget.passages,limit=120,rerank_limit=32)


def test_no_guaranteed_seat_on_tie_non_subset_or_exact_query():
    base=[row(i,"制度权威") for i in range(32)]
    for query in ("制度安排与权威","“制度安排”",""):
        assert rs.compete(query,base,[row("x","制度安排")],limit=32)==(base,[])
    base[21]=row(21,"制度")
    new,changes=rs.compete("制度安排与权威",base,[row("x","制度安排")],limit=32)
    assert len(changes)==1 and new[21]["id"]=="x" and base[21] in new[32:]
    assert new[25:32]==base[25:32]
    assert rs.compete("制度安排",base,base[:3],limit=32)==(base,[])


def test_candidate_beyond_primary_pool_is_never_duplicated():
    base=[row(i) for i in range(32)]+[row("x","制度安排")]
    ranked,changes=rs.compete("制度安排",base,[base[-1]],limit=32)
    assert len(ranked)==33 and ranked[31]==base[-1] and not changes[0]["new"]
    assert rs.compete("制度安排",base,[base[-1]],limit=7)==(base,[])


@pytest.mark.parametrize("size", [40, 80, 120])
def test_reserving_a_new_lead_does_not_evict_another_winner(size):
    from catalog.services.retrieval import route_budget
    base=[row(i) for i in range(135)]
    for i in (size-1, size+1):
        base[i]=row(i,"制度安排")
    offers=[base[size-1],base[size+1],row("new","制度安排")]
    query="制度安排及其理论意义"
    with pytest.raises(ValueError,match="budget_conflict"):
        docs.admit(query,base,offers,RequestBudget({}),RequestBudget.passages,
                   limit=size,rerank_limit=32)
    saves=[]
    budget=RequestBudget({"persist_budget":saves.append})
    out,trades=route_budget.admit(query,base,offers,budget,RequestBudget.passages,
                                  limit=size,rerank_limit=32)
    assert len(trades)==3 and len(saves)==1 and len(out)==len(budget.state["evidence"])==size
    assert len(budget.state["auxiliary"])==2
    assert out[:32]==rs.compete(query,base,offers,limit=32)[0][:32]
    assert route_budget.reserve(base,offers[1:],size)==(base,())
    assert route_budget.reserve(base,offers,size)[1]==(size,)

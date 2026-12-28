from copy import deepcopy
from itertools import groupby

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import continuous_reading as cr
from catalog.services.retrieval import continuous_notes as notes
from catalog.services.retrieval import continuous_review as review
from catalog.services.retrieval import quotation_scope as quotes
from catalog.services.retrieval import continuous_focus as focus
from catalog.services.retrieval import continuous_links as links
from catalog.services.retrieval import continuous_clauses as clauses
from .test_academic_reading import volume,guard


def family(book, width=32):
    plan = book.plan(guard,width)
    groups = [list(u) for _,u in groupby(
        range(len(plan["parts"])), key=lambda i: plan["parts"][i]["group"])]
    for group in groups:
        start, stop = group[0], group[-1]+1
        slots = sum(len(cr.rv.cr.dr.prepare(book,plan,i)[1]) for i in group)
        n, _, b = plan["parts"][stop-1]["ranges"][-1]
        run = dict(first=start,stop=stop,group=plan["parts"][start]["group"],slots=slots,
                   start=plan["parts"][start]["ranges"][0][:2],end=[n,b],flags=[],gaps=[])
        yield plan,run,list(cr.lines(book,plan,run,guard))


def body(book,r):
    return "".join(book.verify(r.proof))


def answer(req, labels):
    handle, task, data, shape, limit = req
    return dict(input=handle, model="m", request=digest(["m",task,data,shape,limit]), reply=labels)


def test_repartitions_across_original_windows_and_adjacent_pages_only():
    book = volume("村民说：“"+("甲🌳"*19)+"。他们不", "同意。”我未见证据。",
                  " ", "但另一人另有说法。")
    p,run,rows = next(family(book))
    assert len(rows)==4
    assert set(rows[0].flags) >= {"quote_continues","window_join"}
    assert {"physical_join","quoted_before"} <= set(rows[1].flags)
    assert "quoted_before" not in rows[2].flags
    assert book.verify(rows[1].proof) == ["他们不","同意。”"]
    assert rows[2].stream != rows[3].stream
    assert list(cr.packets(book,rows)) == [(0,3),(3,4)]
    assert not cr.context(book, rows, 0, 3)[0]["后文"]
    assert not cr.context(book, rows, 3, 4)[0]["前文"]
    with pytest.raises(ValueError,match="gap"):
        cr.context(book, rows, 1, 4)
    assert sum(cr.reconcile(book,p,run,rows,guard).values()) == run["slots"]
    for bad in [rows[:-1],rows[:1]+rows,rows[::-1]]:
        with pytest.raises(ValueError):
            cr.reconcile(book,p,run,bad,guard)
    others = next(family(book,100))[2]
    assert [r.proof for r in rows]==[r.proof for r in others]


def test_headings_and_cut_edges_never_mix():
    book = volume("第一节我认为","不能同意。第二节为什么？",
                  headings=[dict(page=1,start=0,order=0,id="h"),dict(page=2,start=5,order=1,id="b")])
    (_,_,a),(_,_,b) = family(book)
    assert [body(book,r) for r in a+b]==["第一节我认为不能同意。","第二节为什么？"]
    assert cr.context(book,a,0,1)[0]["后文"]==""
    assert cr.context(book,b,0,1)[0]["前文"]==""


def test_shuffled_or_stale_window_rejected():
    book=volume("重复。"*60)
    p,r,rows=next(family(book))
    with pytest.raises(ValueError, match="partial_run"):
        list(cr.lines(book,p,dict(r,stop=1),guard))
    with pytest.raises(ValueError,match="start_moved"):
        list(cr.lines(book,p,dict(r,start=[1,1]),guard))
    changed=deepcopy(p)
    changed["parts"][0]["proof"]="other"
    with pytest.raises(ValueError,match="changed_window"):
        list(cr.lines(book,changed,r,guard))
    with pytest.raises(ValueError):
        list(cr.lines(volume("重复。"*60,rev="new"),p,r,guard))
    assert len(rows)==60 and len(list(cr.packets(book,rows)))==3


def test_only_labels_matching_the_actual_prompt_and_numbering_survive():
    book=volume("有人指出。这个结论有条件。为何？")
    p,r,rows=next(family(book))
    req=cr.request(book,rows,0,2,"m")
    valid=answer(req,{"1":"引述","2":"限定"})
    assert cr.bind(book,rows,0,2,"m",valid)==[[rows[0].proof["id"],"引述"],[rows[1].proof["id"],"限定"]]
    for bad in [dict(valid,model="z"),dict(valid,request="wrong"),dict(valid,input="wrong"),
                answer(req,{"1":"引述"}),answer(req,{"1":"引述","2":"限定","3":"问题"}),
                answer(req,{"1":"引述","2":"已通过"})]:
        with pytest.raises(ValueError):
            cr.bind(book,rows,0,2,"m",bad)
    with pytest.raises(ValueError):
        cr.bind(book,rows,1,3,"m",valid)


def interpret(modify=lambda v:v, *, extra=False, **kwargs):
    first = ("前面的话。我认为共同体的边界依赖交", "往方式。仅限于本次调查。后面的话。")
    book = (volume(*first,"所谓交往说明了什么？",headings=[dict(page=3,start=0,id="later",order=1)])
            if extra else volume(*first))
    _,run,rows = next(family(book))
    req = notes.request(book,rows,1,3,"m")
    assert req[2]["前文"]=="前面的话。" and req[2]["后文"]=="后面的话。"
    item = dict(类型="理论命题",问题="边界如何形成？",释义="边界与交往有关。",原词="交往",
                发言="作者",姓名="我",判断="肯定",依据=["1"],限定=["2"],异议=[])
    item.update(kwargs)
    raw = dict(提案=modify([item]), 待查="核对分析单位")
    roles = {v.proof["id"]:k for v,k in zip(rows,["语境","论点","限定","语境"],strict=True)}
    return book, rows, notes.bind(book,run,rows,1,3,"m",roles,answer(req,raw))


def test_voice_and_term_bind_without_creating_authority():
    book,rows,record = interpret()
    u, = record["nodes"]
    assert u["voice"]=="未明" and u["suggested_voice"]=="作者" and not u["speaker_verified"]
    assert book.verify(u["mentions"][0])==["交","往"]
    assert book.verify(u["frames"][0]["parts"]["speaker"])==["我"]
    assert u["review_flags"] and not u["publication_eligible"] and not u["retrieval_eligible"]
    assert u["evidence"][:2]==[dict(ref=rows[1].proof,role="supports"),dict(ref=rows[2].proof,role="qualifies")]
    notebook = notes.project(book,[record])
    assert len(notebook.notes)==1 and not notebook.graph.collection(kind="reading_lead")
    for r in rows:
        assert r.proof["id"] in notebook.proofs
    for ref in notebook.proofs:
        assert not notes.project(book,[record],[ref]).graph.nodes
    u["statement"]="替换解释"
    with pytest.raises(ValueError,match="changed_draft"):
        notes.project(book,[record])


@pytest.mark.parametrize("change,reason", [
    (dict(依据=[]), "missing_basis"),
    (dict(依据=["1","2"]), "multiple_roles_need_clauses"),
    (dict(限定=["3"]), "indices"),
    (dict(类型="已审核"), "field"),
    (dict(姓名=0), "field"),
    (dict(新增="未经要求"), "fields"),
])
def test_bad_proposal_is_held_individually(change,reason):
    _,_,record=interpret(lambda items:[*items, {**items[0],**change}])
    assert len(record["nodes"])==1 and record["holds"]==[[1,reason]]


def test_no_proposal_and_missing_term_remain_explicit():
    book,_,record=interpret(lambda _:[])
    assert record["empty"] and not notes.project(book,[record]).graph.nodes
    _, rows, record=interpret(原词="想象",姓名="张三",限定=[])
    u, = record["nodes"]
    assert not u["term"] and not u["mentions"]
    assert {"check_omitted_context","missing_term","missing_speaker_frame"} <= set(u["review_flags"])
    assert u["revisit"] == [rows[2].proof["id"]]


def test_original_window_accounting_and_dependencies():
    book=volume("方法。"*15,"未完。")
    plan,run,rows=next(family(book))
    data,keys = {},[]
    for a,b in cr.packets(book,rows):
        req = cr.request(book,rows,a,b,"m")
        keys.append(req[0])
        data[req[0]]=answer(req,{k:"方法" for k in req[2]["逐句"]})
    atlas = dict(snapshot=book.snapshot,plan=digest(plan),runs=[run])
    saved = dict(atlas=digest(atlas),snapshot=book.snapshot,run=run,requests=keys,
                 route=digest([vars(row) for row in rows]))
    reopened, labels=review.assignments(book,plan,atlas,saved,"m",data.get,guard)
    assert rows==reopened and len(labels)==len(rows)
    assert len(plan["parts"])==2
    leaves = dict(snapshot=book.snapshot,plan=digest(plan),by_order=[[1,[0]],[2,[0,1]]])
    original = dict(snapshot=book.snapshot,visited=[[0,plan["parts"][0]["proof"]]],
        counts=dict(visited=1,blocked=1,partial=0,eligible=0,unread=1,blank=0,touched=10),
        leaves={"待补读":1,"尚未处理":1})
    result = review.ledger(book,plan,run,rows,labels,original,leaves,guard)
    assert result["counts"]["visited"]==2 and result["counts"]["unread"]==0
    assert result["leaves"]=={"待补读":2}
    assert result==review.ledger(book,plan,run,rows,labels,result,leaves,guard)
    with pytest.raises(ValueError,match="missing_role"):
        review.ledger(book,plan,run,rows,{},original,leaves,guard)
    with pytest.raises(ValueError,match="different_sentences"):
        review.assignments(book,plan,atlas,dict(saved,route="stale"),"m",data.get,guard)


def test_quote_monitor_stops_at_gap_and_reaches_later_closure():
    book=volume("有人说：“听说。甲说。是的。”事情如此。", "", "“另一个说法。前因不明。")
    _,_,rows = next(family(book))
    flags=review.risks(rows, {r.proof["id"]:"引述" for r in rows})
    assert flags["longest_carry"]==2 and flags["quoted_before"]==3
    assert flags["check_quote_scope"]==0


def test_quote_marks_are_not_speaker_edges():
    book=volume("他说：“她讲‘举例’。","结束。”这段“只有开头", " ", "”这是另一页。don’t")
    plan,run,_=next(family(book))
    result=quotes.audit(book,plan,run,guard)
    assert result["counts"]==dict(markers=7,pairs=2,nested=2,physical_join=1,
                                  unmatched_open=1,unmatched_close=1,word_internal=1)
    for r in result["records"]:
        refs=quotes.markers(book,r)
        if "unmatched_open" in r["flags"]:
            assert len(refs)==1 and refs[0]["segments"][0]["page_number"]==2
        if "physical_join" in r["flags"]:
            assert [p["segments"][0]["page_number"] for p in refs]==[1,2]
    with pytest.raises(ValueError,match="moved_marker"):
        quotes.markers(book,dict(open=[1,1,"“"],close=None))


def test_unclosed_quote_stops_at_heading_even_on_same_page():
    book=volume("开头“话。下一章。”", headings=[dict(page=1,start=5,order=1,id="chapter")])
    readings=[quotes.audit(book,p,run,guard)["counts"] for p,run,_ in family(book)]
    assert readings[0]["unmatched_open"]==readings[1]["unmatched_close"]==1
    assert all(not r["pairs"] for r in readings)


def test_outline_question_is_distinct_from_extraction_and_replays_exactly():
    book=volume("我认为应该区分两种分工。只有熟悉现场才有可能。")
    p,run,rows=next(family(book))
    req=focus.request(book,rows,0,2,"m")
    roles={r.proof["id"]:"论点" for r in rows}
    result=answer(req,dict(类型="理论命题",问题="有何条件？",释义="应当区分两种分工。",原词="分工",
                           发言="作者",姓名="我",判断="肯定",依据=["1"],限定=["2"],异议=[],待查="主语"))
    data=focus.bind(book,run,rows,0,2,"m",roles,result)
    u,=data["nodes"]
    assert u["outline_only"] and u["protocol"]==focus.VERSION
    with pytest.raises(ValueError):
        notes.bind(book,run,rows,0,2,"m",roles,result)
    graph=notes.project(book,[data])
    receipt=dict(roles=["r"],entries=[[0,2,req[0],digest(result),digest(data)]],
                 graph=digest(graph.dependency_map()))
    saved=dict(requests=["r"],run=run)
    items, notebook=review.replay(book,rows,roles,"m",saved,receipt,lambda *a:result,guard,compiler=focus)
    assert items==[data] and notebook.dependency_map()==graph.dependency_map()
    with pytest.raises(ValueError):
        review.replay(book,rows,roles,"m",saved,dict(receipt,entries=[]),lambda *a:result,guard,compiler=focus)


@pytest.mark.parametrize("work,edition,direction", [
    ("w","translation","edition"), ("elsewhere","later","across")
])
def test_term_is_a_reason_to_compare_not_an_assertion(work,edition,direction):
    from catalog.services.academic_reading import Volume
    source,_,record=interpret()
    _,run,_=next(family(source))
    notebook=notes.project(source,[record])
    probe,=links.probes(source,notebook,run)
    assert source.verify(probe.ref)==["交","往"]
    book=volume("交往。所谓交往仅限于双方见面。所谓交往是另一用法。",rev="remote")
    remote=Volume(dict(book.source,edition=edition,work=work),book.pages,[])
    rows,stats=links.scan(remote,[probe],guard)
    assert stats["form_lines"]==3 and stats["cued_pairs_"+direction]==2
    assert {v["record"]["cue"] for v in rows} >= {"condition","definition"}
    assert len({v["record"]["cue"] for v in rows})==len(rows)
    graph=links.graph([notebook],rows)
    assert not graph.collection(kind="reading_lead")
    assert not links.graph([],rows).nodes
    for entry in rows:
        item=entry["record"]
        assert item["direction"]==direction and item["meaning"]=="unverified"
        assert remote.verify(entry["word"])==["交往"]
        assert item["id"] in graph.nodes
        for target in item["refs"]+item["parents"]+[probe.note]:
            assert item["id"] not in links.graph([notebook],rows,withdrawn=[target]).nodes
    forged=deepcopy(rows)
    forged[0]["record"]["publication_eligible"]=True
    with pytest.raises(ValueError,match="modified_link"):
        links.graph([notebook],forged)


def test_within_never_uses_the_original_pages_or_an_unbound_term():
    source,_,record=interpret()
    _,run,_=next(family(source))
    notebook=notes.project(source,[record])
    probe,=links.probes(source,notebook,run)
    assert not links.scan(source,[probe],guard)[0]
    src,_,later=interpret(extra=True)
    with pytest.raises(ValueError,match="different_origin"):
        links.scan(src,[probe],guard)
    _,section,_=next(family(src))
    fresh,=links.probes(src,notes.project(src,[later]),section)
    rows,_=links.scan(src,[fresh],guard)
    assert rows and all(r["record"]["direction"]=="within" and
                        r["line"]["segments"][0]["page_number"]==3 for r in rows)
    _,_,other=interpret(原词="从未出现的词")
    assert not list(links.probes(source,notes.project(source,[other]),run))


def test_clause_check_can_keep_both_sides_of_a_sentence_and_both_physical_pages():
    book=volume("我认为交","往很重要，但只适用于本村。")
    _,run,rows=next(family(book))
    roles={rows[0].proof["id"]:"论点"}
    req=focus.request(book,rows,0,1,"m")
    initial=answer(req,dict(类型="理论命题",问题="何种关系？",释义="交往重要。",原词="交往",
                           发言="作者",姓名="我",判断="肯定",依据=["1"],限定=["1"],异议=[],待查=""))
    review=clauses.request(book,rows,0,1,"m",initial)
    assert review[2]["原文"]==[["1","1","我认为交往很重要，"],["2","1","但只适用于本村。"]]
    assert "限定" not in review[2] and "发言" not in review[2]
    def bind(**changes):
        data=dict(依据="1",限定="2",异议="无",覆盖="有直接依据",疑点="")
        data.update(changes)
        return clauses.bind(book,run,rows,0,1,"m",roles,initial,answer(review,data))
    v=bind()
    assert v["state"]=="held" and not v["retrieval_eligible"] and not v["publication_eligible"]
    assert v["same_sentence"] and not v["flags"] and v["voice"]=="未明"
    assert book.verify(v["selected"][0]["ref"])==["我认为交","往很重要，"]
    assert book.verify(v["selected"][1]["ref"])==["但只适用于本村。"]
    assert len(v["dependencies"])==3
    assert "same_clause" in bind(限定="1")["flags"]
    assert "unrecovered_qualifies" in bind(限定="无")["flags"]
    assert "weak_basis" in bind(依据="无")["flags"]
    with pytest.raises(ValueError,match="wrong_clause"):
        bind(依据="3")
    with pytest.raises(ValueError,match="invalid_review"):
        bind(覆盖="已通过")


def test_continuous_clauses_agree_with_single_page_review():
    book=volume("我说，甲。另一人说：“乙。”")
    _,_,rows=next(family(book))
    old=clauses.prior.clauses(book,{str(i):r.proof for i,r in enumerate(rows,1)})
    body,parts=clauses.sections(book,rows)
    assert old==(body,{k:v[:2] for k,v in parts.items()})

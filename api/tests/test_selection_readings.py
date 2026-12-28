from copy import deepcopy

import pytest

from catalog.services.research.selection_readings import SelectionReadings, _match, _ranges
from .test_ordered_routes import inputs, guard
from .test_result_readings import case
from .test_academic_reading import volume


def test_exact_quote_partial_selection_and_other_uses(case):
    graph,state,actor,g,view,support,limit,lookup = case
    book,record,*_ = inputs()
    index = SelectionReadings(actor,g,view(),graph,guard)
    cross = record["entries"][0]["selected"][0]["ref"]
    partial = book.evidence([(2,0,2)])
    direct = index.view.positions[support]["proof"]
    one,two,three = index.lookup_many(book,[cross,partial,direct])
    assert set(one["matches"])==set(two["matches"])=={cross["id"]}
    assert one["matches"][cross["id"]]["relation"]=="same_range"
    assert two["matches"][cross["id"]]==dict(relation="inside_excerpt",overlap=partial["segments"])
    assert two["originals"]==one["originals"]=={cross["id"]:cross}
    assert len(two["return_pages"])==1 and len(two["pages"][cross["id"]])==2
    assert two["selection"]==partial and two["publication"] is False and two["academic_acceptance"] is None
    assert "page=2&revision" in two["return_pages"][0]
    assert one["units"]==two["units"] and one["units"]!=three["units"]
    assert set(three["originals"])=={support,limit}
    assert three["units"][0]["evidence"]==[
        dict(excerpt=support,role="supports",selected=True),
        dict(excerpt=limit,role="qualifies",selected=False)]
    assert lookup.call_count==1 and set(lookup.call_args.args[4])=={limit,support,cross["id"]}
    two["originals"][cross["id"]]["segments"].clear()
    assert one["originals"][cross["id"]]==cross and index.lookup(book,partial)["originals"]==one["originals"]


def test_crossing_two_pieces_not_promoted_to_two_complete_quotes(case):
    graph,state,actor,g,view,support,limit,lookup = case
    book = inputs()[0]
    selection = book.evidence([(1,5,10)])
    out = SelectionReadings(actor,g,view(),graph,guard).lookup(book,selection)
    assert set(out["matches"])=={limit,support}
    assert all(m["relation"]=="partial" for m in out["matches"].values())
    assert [(s["start"],s["end"]) for k in (limit,support)
            for s in out["matches"][k]["overlap"]]==[(5,7),(7,10)]
    assert len(out["units"])==1 and all(u["selected"] for u in out["units"][0]["evidence"])


def test_no_inference_from_other_identical_words_whitespace_or_gaps():
    book = volume("甲乙\n甲乙")
    assert not _match(book,[(1,0,2)],[(1,3,5)])
    assert not _match(book,[(1,0,3)],[(1,2,5)])
    assert not _match(book,[(1,0,2)],[(1,2,5)])
    assert not _match(book,[(1,0,1),(1,4,5)],[(1,1,4)])
    joined = _ranges(book,book.evidence([(1,0,1),(1,1,3)]))
    assert _match(book,joined,[(1,0,3)])["relation"]=="same_range"
    assert _match(book,joined,[(1,0,2)])["relation"]=="contains_excerpt"


def test_many_discontinuous_intersections_are_separate_highlights():
    book = volume("字"*400)
    left = [(1,4*i,4*i+3) for i in range(100)]
    right = [(1,4*i+2,4*i+5) for i in range(99)]
    result = _match(book,left,right)
    assert len(result["overlap"])==198
    assert all(v["end"]==v["start"]+1 for v in result["overlap"])


def test_scope_and_malformed_source_fail_closed(case):
    graph,state,actor,g,view,support,limit,lookup = case
    book = inputs()[0]
    selection = book.evidence([(1,8,10)])
    with pytest.raises(PermissionError):
        SelectionReadings(object(),g,view(),graph,guard)
    service = SelectionReadings(actor,g,view(),graph,guard)
    for field in ("id","work","asset","edition","rev","revision"):
        with pytest.raises(ValueError,match="evidence_changed"):
            service.lookup(book,dict(selection,**{field:"other"}))
    for field in ("content_hash","page_id","printed_label"):
        stale = deepcopy(selection)
        stale["segments"][0][field]="other"
        with pytest.raises(ValueError,match="evidence_changed"):
            service.lookup(book,stale)
    for selections in ([],[selection]*65):
        with pytest.raises(ValueError,match="batch_limit"):
            service.lookup_many(book,selections)
    book.source["revision"]="later"
    with pytest.raises(ValueError,match="outside_scope"):
        service.lookup(book,selection)
    lookup.assert_not_called()


def test_excluded_qualifier_or_withdrawal_removes_entire_backlink(case):
    graph,state,actor,g,view,support,limit,lookup = case
    book = inputs()[0]
    original = view()
    proof = original.positions[support]["proof"]
    blocked = view({proof["edition"]:{1:[(0,3)]}})
    answer = SelectionReadings(actor,g,blocked,graph,guard).lookup(book,proof)
    assert not any(answer[k] for k in ("units","originals","pages","matches"))
    lookup.assert_not_called()
    service = SelectionReadings(actor,g,original,graph,guard)
    def hold(v,g,a,s,ids,c):
        state[:] = ["hold",{limit}]
        return dict.fromkeys(ids)
    lookup.side_effect = hold
    with pytest.raises(ValueError,match="changed_readings"):
        service.lookup(book,proof)


def test_split_window_and_rechunk_do_not_change_source(case):
    graph,state,actor,g,view,support,limit,lookup = case
    book = inputs()[0]
    v = view()
    first = book.evidence([(1,8,9)])
    before = SelectionReadings(actor,g,v,graph,guard).lookup(book,first)
    v.positions[support]["whole"] = []
    after = SelectionReadings(actor,g,v,graph,guard).lookup(book,first)
    assert before==after and list(before["matches"])==[support]


def test_scoped_fetch_repeats_volume_proof_contract_and_omits_unrelated_pages(case,monkeypatch):
    from catalog.services.research import selection_readings as service
    from catalog.services.research.reading_candidates import BookCandidates
    book = inputs()[0]
    graph,state,actor,g,view,support,limit,lookup = case
    partition = BookCandidates(graph.task.readings,{},guard,guard)
    calls = []
    def load(item,access,numbers,check):
        calls.append(set(numbers))
        return service._SelectionVolume(item,100,{n:book.pages[n-1] for n in numbers})
    monkeypatch.setattr(service,"_read_pages",load)
    def use(user,choice):
        return service.selection_links(user,g,partition,graph,book.source,[choice],guard)
    partial = book.evidence([(2,1,2)])
    with pytest.raises(PermissionError):
        use(object(),partial)
    with pytest.raises(ValueError,match="wrong_source"):
        use(actor,dict(partial,rev="old"))
    assert calls==[]
    one, = use(actor,partial)
    assert calls==[{1,2}]
    assert len(next(iter(one["originals"].values()))["segments"])==2
    assert one==SelectionReadings(actor,g,view(),graph,guard).lookup(book,partial)
    missing = service._SelectionVolume(book.source,100,{2:book.pages[1]})
    with pytest.raises(ValueError,match="unbound_page"):
        missing.verify(next(iter(one["originals"].values())))


def test_repeated_characters_cannot_open_an_unrelated_draft_and_no_negative_counts(case):
    graph,state,actor,g,view,support,limit,lookup = case
    book = inputs()[0]
    selection = book.evidence([(2,5,8)])
    out = SelectionReadings(actor,g,view(),graph,guard).lookup(book,selection)
    assert out["selection"]==selection and not any(out[k] for k in ("units","matches","originals","pages"))
    lookup.assert_not_called()


def test_two_pointer_intersections_match_independent_codepoint_sets():
    from random import Random
    rng = Random(2409)
    book = volume("一 二甲乙丙丁\n" * 6,"甲乙零戊" * 13)
    def sample():
        source = set()
        for n,p in enumerate(book.pages,1):
            source.update((n,i) for i in rng.sample(range(len(p.text)),rng.randrange(1,len(p.text))))
        return source,_ranges(book,book.evidence([(n,i,i+1) for n,i in sorted(source)]))
    for _ in range(200):
        a,selected = sample()
        b,original = sample()
        actual = _match(book,selected,original)
        shared = a & b
        if not any(book.pages[n-1].text[i].strip() for n,i in shared):
            assert actual is None
            continue
        assert {(s["page_number"],i) for s in actual["overlap"] for i in range(s["start"],s["end"])}==shared
        assert actual["relation"]==("same_range" if a==b else "contains_excerpt" if a>b
                                    else "inside_excerpt" if a<b else "partial")

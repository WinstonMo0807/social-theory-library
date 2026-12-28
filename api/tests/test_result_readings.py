from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from catalog.services.research.reading_candidates import BookCandidates
from catalog.services.research.result_readings import ResultReadings
from catalog.services.retrieval import route_documents as docs
from .test_book_knowledge import working, drain, guard


@pytest.fixture
def case():
    graph,record,state = working()
    drain(graph)
    actor,gen = object(), SimpleNamespace(pk="g")
    def auth(user,view,g):
        if user is not actor:
            raise PermissionError
        view.check_scope(view.scope,g.pk)
        return ["public"],list(view.scope)
    with patch.object(docs,"expected_scope",side_effect=auth), patch.object(
        docs,"reconstruct",side_effect=lambda v,g,a,s,ids,c:dict.fromkeys(ids)) as lookup:
        live = graph.task.readings
        ed, = live.index.guide.scope
        def view(excluded=None):
            return BookCandidates(live,excluded or {},guard,guard).restrict(actor,gen,[ed])
        first,other = record["entries"]
        support,limit = [p["ref"]["id"] for p in other["selected"]]
        yield graph,state,actor,gen,view,support,limit,lookup


def test_keep_original_order_and_explicit_roles(case):
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    lookup_index = ResultReadings(actor,g,v,graph,guard)
    hits = {support:v.documents[support]}
    original = deepcopy(hits)
    result = lookup_index.resolve(hits)
    row, = result["units"]
    assert hits==original and row["state"]=="machine_draft"
    assert result["academic_acceptance"] is None and result["publication"] is False
    assert [(p["role"],p["coverage"],p["hits"]) for p in row["evidence"]]==[
        ("supports","whole",[support]),("qualifies","outside",[])]
    assert set(result["originals"])=={support,limit}
    assert set(lookup.call_args.args[4])=={support,limit}
    result["originals"][support]["segments"].clear()
    hits[limit] = v.documents[limit]
    repeat, = lookup_index.resolve(hits)["units"]
    assert len(repeat["evidence"])==2 and all(p["hits"] for p in repeat["evidence"])
    reverse, = lookup_index.resolve({limit:hits[limit]})["units"]
    assert reverse["evidence"][0]["coverage"]=="outside"


def test_hidden_limit_hides_interpretation_and_changed_access_fails_closed(case):
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    loc = v.documents[limit]
    s = loc["segments"][0]
    other = view({loc["edition"]:{s["page_number"]:[(s["start"],s["end"])]}})
    assert support in other.positions and limit not in other.positions
    hits = {support:v.documents[support]}
    assert not ResultReadings(actor,g,other,graph,guard).resolve(hits)["units"]
    with pytest.raises(PermissionError):
        ResultReadings(object(),g,v,graph,guard)
    reading = ResultReadings(actor,g,v,graph,guard)
    with pytest.raises(ValueError,match="wrong_hits"):
        reading.resolve({support:dict(v.documents[support],revision="old")})
    with pytest.raises(ValueError,match="wrong_hits"):
        reading.resolve({support:dict(v.documents[support],edition="foreign")})
    lookup.assert_not_called()
    def interrupt(v,g,a,s,ids,c):
        state[:] = ["withdrawn",{limit}]
        return dict.fromkeys(ids)
    lookup.side_effect = interrupt
    with pytest.raises(ValueError,match="changed_readings"):
        reading.resolve(hits)
    with pytest.raises(ValueError,match="changed_readings"):
        reading.resolve(hits)


def test_fragment_not_promoted_to_a_whole_source(case):
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    v.positions[support]["whole"] = []
    result = ResultReadings(actor,g,v,graph,guard)
    assert not result.resolve({support:v.documents[support]})["units"]
    lookup.assert_not_called()
    row, = result.resolve({p:v.documents[p] for p in (support,limit)})["units"]
    assert row["evidence"][0]["coverage"]=="overlap"
    lookup.side_effect = lambda *args:{}
    with pytest.raises(ValueError,match="incomplete_recheck"):
        result.resolve({limit:v.documents[limit]})


def test_verify_original_characters_separately_from_the_route(case,monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from scholar.result_readings import inspect
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    reading = ResultReadings(actor,g,v,graph,guard)
    hits = {support:v.documents[support]}
    result = reading.resolve(hits)
    counts,shown,added = inspect(v,graph,hits,result,set(graph.links))
    assert counts["qualifies"]==counts["extended"]==1
    assert shown=={support} and added=={limit}
    result["units"][0]["evidence"][1]["role"] = "opposes"
    with pytest.raises(ValueError,match="different_roles"):
        inspect(v,graph,hits,result,set(graph.links))
    result["units"].clear()
    with pytest.raises(ValueError,match="missing_interpretation"):
        inspect(v,graph,hits,result,set(graph.links))


def test_complete_cross_page_quote_and_only_its_first_page(case):
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    cross, = set(v.documents) - {support,limit}
    loci = v.documents[cross]
    assert len(loci["segments"])==2
    reading = ResultReadings(actor,g,v,graph,guard)
    result = reading.resolve({cross:loci})
    assert len(result["originals"][cross]["segments"])==2
    assert not (result["originals"].keys() & {support,limit})
    with pytest.raises(ValueError,match="wrong_hits"):
        reading.resolve({cross:dict(loci,segments=loci["segments"][:1])})


def test_optional_reading_retains_conditions_and_does_not_replace_a_primary(case):
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    reading = ResultReadings(actor,g,v,graph,guard)
    cross, = set(v.documents) - {support,limit}
    hits = {cross: v.documents[cross]}
    original = deepcopy(hits)
    reply = reading.companion(hits,"比较收入")
    assert hits == original and reply["suggested"] == [support]
    assert reply["mode"] == "additional_reading" and not reply["publication"]
    assert reply["academic_acceptance"] is None and set(reply["originals"]) == {support,limit}
    assert set(lookup.call_args.args[4]) == {support,limit}
    row, = reply["units"]
    assert row["state"] == "machine_draft"
    assert [(use["role"], use["coverage"]) for use in row["evidence"]] == [
        ("supports","outside"), ("qualifies","outside")]
    assert all("revision="+reply["originals"][pid]["rev"] in url for pid,url in reply["pages"].items())
    reply["originals"][support]["segments"].clear()
    assert v.positions[support]["proof"]["segments"]
    for hit in (support,limit):
        # Already available by following a direct result. Do not show the same draft twice.
        assert not reading.companion({hit:v.documents[hit]},"比较收入")["units"]
    assert not reading.companion({},'“比较收入”')["units"]
    assert not reading.companion({},"比较收入", limit=0)["suggested"]
    assert reading.companion({},"部分村落")["suggested"] == [cross]
    assert len(reading.companion({},"部分村落")["originals"][cross]["segments"]) == 2
    for n in (-1,9,True):
        with pytest.raises(ValueError,match="invalid_limit"):
            reading.companion({},"比较收入",limit=n)


def test_companion_does_not_promote_comparisons_or_drop_a_withheld_limit(case,monkeypatch):
    from catalog.services.retrieval.route_search import Offer
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    reading = ResultReadings(actor,g,v,graph,guard)
    monkeypatch.setattr(v,"suggest",lambda *args,**kw:[Offer(support,support,limit,"comparison","linked_reading",False)])
    assert not reading.companion({},"比较收入")["units"]
    span = v.documents[limit]["segments"][0]
    excluded = {v.documents[limit]["edition"]:{span["page_number"]:[(span["start"],span["end"])]}}
    hidden = ResultReadings(actor,g,view(excluded),graph,guard)
    assert not hidden.companion({},"比较收入")["units"]
    lookup.assert_not_called()


def test_companion_rechecks_withdrawal_during_materialization(case):
    graph,state,actor,g,view,support,limit,lookup = case
    reading = ResultReadings(actor,g,view(),graph,guard)
    def withdraw(v,g,a,s,ids,c):
        state[:] = ["withdrawn",{limit}]
        return dict.fromkeys(ids)
    lookup.side_effect = withdraw
    with pytest.raises(ValueError,match="changed_readings"):
        reading.companion({},"比较收入")


def test_companion_inspector_checks_originals_before_counting(case,monkeypatch):
    from pathlib import Path
    from catalog.services.retrieval.route_search import tokens
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from scholar.companion_reading import inspect
    graph,state,actor,g,view,support,limit,lookup = case
    v = view()
    engine = ResultReadings(actor,g,v,graph,guard)
    primary = engine.resolve({})
    reply = engine.companion({}, "比较收入")
    words = tokens("比较收入")
    result = inspect(v,graph,{},primary,reply,words)
    assert result["seeds"] == 1 and result["excerpts"] == 2 and result["qualifies"] == 1
    with pytest.raises(ValueError,match="not_new"):
        inspect(v,graph,{},primary,reply,set())
    with pytest.raises(ValueError,match="repeated_draft"):
        inspect(v,graph,{},reply,reply,words)
    reply["originals"][limit]["segments"][0]["end"] += 1
    with pytest.raises(ValueError,match="wrong_page"):
        inspect(v,graph,{},primary,reply,words)

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import worksheet_sources as policy, worksheet_review as review
from .test_book_knowledge import working, drain
from .test_ordered_wiki import Journal, Native, send
from .test_worksheet_cycle import four


@pytest.fixture
def pilot(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from books import worksheet_sources
    return worksheet_sources


def setup():
    graph, record, state = working()
    drain(graph)
    sheet, = graph.task.pages.values()
    a,b = sheet.blocks
    bare = sheet.render()
    item = dict(voice="未明",hold=False,reasons=[],publication_eligible=False,retrieval_eligible=False)
    findings = {a:dict(item,reasons=["reported"]), b:item}
    _, current = review.revisions(sheet,bare,findings,{a,b})
    bound = policy.BoundWorksheet(sheet,bare,current,findings,{a,b})
    return graph, record, state, bound, a, b, current


@pytest.mark.parametrize("target", ["annotated","other","context","revision"])
def test_whole_source_and_local_holds_propagate_without_early_return(target):
    graph, record, state, bound, a, b, current = setup()
    task = graph.task
    assert bound.current(task)==current
    source = {"annotated":graph.links[a].note,"other":graph.links[b].note,
              "context":record["context"][0]["id"],"revision":record["context"][0]["rev"]}[target]
    state[:] = ["hold",{source}]
    with pytest.raises(ValueError,match="pending_recheck"):
        bound.current(task)
    drain(graph)
    result = bound.current(task)["draft"]
    surviving = {"annotated":{b},"other":{a}}.get(target,set())
    assert set(dict(result["dependencies"]))==surviving
    assert all((text in result["content"]) == (uid in surviving) for uid,text in bound.sheet.blocks.items())
    assert (review.NOTICE in result["content"]) == (a in surviving)
    assert ("https://" in result["content"]) == bool(surviving)
    assert not result["publication_eligible"] and not result["retrieval_eligible"]
    state[:] = ["unhold", set()]
    with pytest.raises(ValueError,match="pending_recheck"):
        bound.current(task)
    drain(graph)
    assert bound.current(task)==current


@pytest.mark.parametrize("fault",["foreign","modified","notice","deps","missing"])
def test_foreign_or_mutated_review_cannot_resume(fault):
    graph, _, _, bound, a, b, _ = setup()
    if fault=="foreign":
        graph,_,_=working(public=False,title="")
        drain(graph)
    if fault=="modified":
        bound.sheet.blocks[b]+="改动"
    if fault=="notice":
        bound.warnings[a] = ""
    if fault=="deps":
        bound.proofs[b] = bound.proofs[a]
    if fault=="missing":
        bound.sheet.graph.nodes[a]["refs"].pop()
    with pytest.raises(ValueError):
        bound.current(graph.task)


def test_unquoted_sentences_are_dependencies_and_are_not_counted_as_direct_evidence():
    graph, record, _, bound, a, b, _ = setup()
    observed = policy.witnesses([record],{a,b})
    assert observed.keys() == {p["id"] for p in record["context"]}
    assert any(direct and context for direct,context in observed.values())
    for mid, (direct,context) in observed.items():
        assert direct | context == bound.sheet.graph.affected({mid}) == {a,b}
        assert not direct & context
    for rows in ([], [record,record], [dict(record,context=[])]):
        with pytest.raises(ValueError):
            policy.witnesses(rows,{a,b})


def native_fixture(pilot):
    pages = four()
    held = deepcopy(pages[2])
    draft = held["draft"]
    draft["content"] += "\n\n> " + pilot.DRILL
    draft["revision"] = digest([draft["content"],draft["dependencies"]])
    previous, extension, remote = Journal(), Journal(), Native()
    for p in pages:
        send(remote,previous,p)
    journal = pilot.Continuation(previous,extension)
    return pages+[held,pages[3]],journal,remote


@pytest.mark.parametrize("lost",[5,6])
def test_lost_reply_is_recovered_without_overwriting_history(pilot,lost):
    pages,j,r = native_fixture(pilot)
    previous = deepcopy(j.previous.entries)
    for p in pages[4:lost-1]:
        send(r,j,p)
    r.interrupt=True
    with pytest.raises(TimeoutError):
        send(r,j,pages[lost-1])
    assert pilot.prefix(r.kb,pages,j)==lost-1
    r.interrupt=False
    pilot.write_series(pages,j,r,lambda:None)
    assert pilot.prefix(r.kb,pages,j)==6
    assert pilot.write_series(pages,j,r,lambda:None)==["complete","complete"]
    assert j.previous.entries==previous and len(r.rows)==6
    assert r.rows[3]["content"]==r.rows[5]["content"]!=r.rows[4]["content"]


@pytest.mark.parametrize("fault", ["proof","missing","later","manual","wrongpage","different","restore"])
def test_drift_rejects_another_send(pilot,fault):
    pages,j,r = native_fixture(pilot)
    send(r,j,pages[4])
    if fault=="proof":
        j.following.entries[5,"verified"]["proof"]="bad"
    if fault=="missing":
        j.previous.entries.pop((4,"verified"))
    if fault=="later":
        j.following.entries[7,"intent"]={}
    if fault=="wrongpage":
        j.following.entries[5,"intent"]["page"]="other"
    if fault=="manual":
        r.rows[-1]["last_edit_source"]="manual"
    if fault=="different":
        r.rows[1]["content"]+="改写"
    if fault=="restore":
        pages[5] = pages[2]
    with pytest.raises((ValueError,RuntimeError)):
        pilot.prefix(r.kb,pages,j)
        pilot.write_series(pages,j,r,lambda:None)
    assert len(r.rows)==5


@pytest.mark.parametrize("fault",["stages","code","target","basis","cause","claim","owner","same_head"])
def test_only_compatible_later_heads_may_reference_an_existing_exercise(pilot,fault):
    from books.verify_worksheet_cycle import same_exercise
    base = dict(selection="private",source="old",knowledge="k",layout="l",publication=False,
                baseline={},stages=["one","two","three","four"],sizes=[15,51,50,51],code=["reader"])
    heads = {"before":base,"after":dict(base,source="new",knowledge="k2",layout="l2")}
    before = dict(parent="before",source="old",code=[],exercise=True,publication=False,target="same",
                  baseline={},stages=list(range(6)),impact=dict(sentence="s",counts=dict(direct=1,context=3)))
    after = dict(deepcopy(before),parent="after",source="new")
    assert same_exercise(before,after,heads.__getitem__)
    assert not same_exercise(before,before,heads.__getitem__)
    if fault in ("stages","code","target"):
        after[fault] = "other"
    if fault=="basis":
        after["impact"]["sentence"]="other"
    if fault=="cause":
        after["impact"]["counts"]["direct"]=2
    if fault=="claim":
        after["publication"]=True
    if fault=="owner":
        heads["after"]["selection"]="other"
    if fault=="same_head":
        after.update(source="old",parent="before")
        after["impact"]["extra"]=True
    with pytest.raises(RuntimeError):
        same_exercise(before,after,heads.__getitem__)


def test_driver_and_only_the_two_allowed_changes(pilot):
    js=pilot.driver()
    assert "page.version===6" in js and "for(const version of [5,4,3,2,1])" in js
    assert "text.includes(job.drill)===(version===5)" in js
    assert "refresh++;return route.abort()" in js and "if(u.origin!==base)" in js
    pages,j,_=native_fixture(pilot)
    for i in (0,1,2,3,4,7,True):
        with pytest.raises(RuntimeError):
            j.put(i,"intent",{})
    client=object.__new__(pilot.Client)
    spec=pages[0]["spec"]
    client.pages, client.slug, client.calls, client.page = pages,spec["slug"],0,"target"
    calls=[]
    def put(path,headers,json):
        calls.append((path,json))
        return SimpleNamespace(status_code=409)
    client.c=SimpleNamespace(session=SimpleNamespace(put=put))
    client.private=client.recheck=lambda:None
    for n in (0,1,True,2,3,4,5,6):
        with pytest.raises(RuntimeError,match="outside_plan"):
            client.apply(spec,"wrong",n)
    with pytest.raises(RuntimeError,match="revision_conflict"):
        client.apply(spec,pages[4]["draft"]["content"],4)
    assert len(calls)==1 and calls[0][1]["version"]==4

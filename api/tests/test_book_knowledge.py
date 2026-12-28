import json

import pytest

from catalog.services.research import book_knowledge as bk
from .test_ordered_routes import inputs, guard, guide


def working(public=True, title="已上架的书名"):
    book, record, view, previous, windows = inputs()
    src = book.source
    if not public:
        src["access"] = "registered"
    packet = dict(input=record["source"]["initial"])
    queue = dict(model=record["source"]["model"], snapshot=book.snapshot,
                 runs=[dict(packets=[]), dict(packets=[packet])])
    summary = dict(runs=[dict(root=0), dict(root=0)])
    args = (book, [record], view, queue, summary)
    result, links, pages = bk.project(*args, previous, "g", windows, title, guard)
    again, _, _ = bk.project(*args, result, "g", None, title, guard)
    assert result == again
    state = ["a", set()]
    allowed = {(src["edition"], src["asset"], src["rev"])} if public else set()
    graph = bk.BookKnowledge(guide([result]), links, pages, allowed, lambda: tuple(state), guard)
    return graph, record, state


def drain(graph):
    while graph.task.readings.pending:
        graph.task.refresh(lambda page: True, guard, limit=1)


def test_chapter_and_direct_roles_agree_before_and_after_withdrawal():
    graph, record, state = working()
    first, other = record["entries"]
    a, b = (x["unit"]["id"] for x in (first, other))
    excerpt = first["selected"][0]["ref"]["id"]
    chapter = graph.links[a].edition, 0
    assert graph.lookup(chapter=chapter) == ()
    with pytest.raises(ValueError, match="pending_recheck"):
        graph.snapshot()
    drain(graph)
    original = graph.snapshot()
    review = graph.review()
    assert review["revisit"] == {a,b}
    assert not review["no_scope"]
    assert len(original["pages"]) == 1
    assert first["unit"]["statement"] not in json.dumps(original, ensure_ascii=False)
    assert {p.unit for _,_,p in graph.lookup(chapter=chapter)} == {a,b}
    role, link, p = graph.lookup(excerpt=excerpt)[0]
    assert role == "supports" and link.section == 1 and p.unit == a
    assert graph.lookup(chapter=(chapter[0],1)) == ()
    state[:] = ["b", {link.note}]
    assert not graph.lookup(excerpt=excerpt)
    assert [p.unit for _,_,p in graph.lookup(chapter=chapter)] == [b]
    drain(graph)
    held = graph.snapshot()
    assert a not in graph.review()["revisit"]
    change = bk.delta(original, held)
    assert change["units"] == dict(added=[], removed=[a], changed=[])
    assert change["pages"]["changed"] == list(original["pages"])
    assert bk.delta(held,original)["units"]["added"] == [a]
    state[:] = ["c", set()]
    assert graph.lookup(excerpt=excerpt) == ()
    drain(graph)
    assert graph.snapshot() == original
    for k in ("generation", "scope", "version"):
        with pytest.raises(ValueError, match="incompatible_scope"):
            bk.delta(original, dict(original, **{k:"other"}))


def test_restricted_and_withdrawn_evidence_cannot_supply_wiki():
    graph, record, state = working(public=False, title="")
    drain(graph)
    assert not graph.snapshot()["pages"] and len(graph.snapshot()["units"]) == 2
    assert not graph.task.targets
    for item in record["entries"]:
        for p in item["selected"]:
            assert p["role"] in [role for role,_,_ in graph.lookup(excerpt=p["ref"]["id"])]
    state[:] = ["b", {record["source"]["response"]}]
    assert not graph.lookup(chapter=(next(iter(graph.links.values())).edition, 0))
    drain(graph)
    assert not graph.snapshot()["units"]
    with pytest.raises(ValueError, match="missing_title"):
        working(title="")


def test_change_during_read_or_failed_check_does_not_return_links():
    graph, _, state = working()
    drain(graph)
    chapter = next(iter(graph.chapters))
    def change():
        state[:] = ["changed", {chapter[0]}]
    graph.check = change
    with pytest.raises(ValueError, match="changed_during_lookup"):
        graph.lookup(chapter=chapter)
    with pytest.raises(ValueError, match="choose_one"):
        graph.lookup()
    state[:] = ["reopen", set()]
    with pytest.raises(ValueError, match="unverified"):
        graph.task.refresh(lambda page: False, guard, limit=1)
    graph.check = guard
    assert not graph.lookup(chapter=chapter)

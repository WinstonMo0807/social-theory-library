from types import SimpleNamespace

import pytest

from catalog.services.research import scan_dependencies as gate
from .test_book_knowledge import working, drain, guard
from .test_ordered_routes import inputs


def exposure(book, record, graph, mid):
    pages = {p.key:dict(page=p.key, checksum=p.checksum, number=p.number, state="no_signal")
             for p in book.pages}
    view = SimpleNamespace(book=book, entries=graph.links)
    use = gate.Dependencies()
    use.include(view, [record], pages, {mid:True}, guard)
    return use


@pytest.mark.parametrize("public", [True, False])
def test_disputed_source_also_withholds_machine_context_before_ranking(public):
    graph, record, state = working(public=public)
    book, original, _, _, _ = inputs()
    assert original == record
    first, other = record["entries"]
    direct = first["selected"][0]["parent"]["id"]
    use = exposure(book, record, graph, direct)
    active = graph.links.keys()
    drain(graph)
    trace = use.trace(graph, active)[direct]
    assert first["unit"]["id"] in trace["direct"] and other["unit"]["id"] in trace["context"]
    before = gate.render(graph, active, guard)
    assert before["positions"] and before["routes"] and bool(before["sheets"]) == public
    state[:] = ["second", {direct}]
    with pytest.raises(ValueError, match="pending_or_withdrawn"):
        gate.render(graph, active, guard)
    drain(graph)
    excluded = gate.render(graph, active-use.affected({direct}), guard)
    assert not excluded["positions"] and not excluded["routes"]
    if public:
        assert excluded["sheets"] != before["sheets"]
        assert all(not t[1] for t in excluded["sheets"].values())
    state[:] = ["third", set()]
    with pytest.raises(ValueError):
        gate.render(graph, active, guard)
    drain(graph)
    assert gate.render(graph, active, guard) == before


def test_refuse_unknown_context_and_partial_claim_list():
    graph, record, _ = working()
    book, _, _, _, _ = inputs()
    mid = record["context"][0]["id"]
    use = exposure(book, record, graph, mid)
    with pytest.raises(ValueError, match="unknown_source"):
        use.affected({"unknown"})
    with pytest.raises(ValueError, match="different_units"):
        use.trace(graph, set())
    use.exposed[mid].clear()
    with pytest.raises(ValueError, match="different_context"):
        use.trace(graph, graph.links.keys())

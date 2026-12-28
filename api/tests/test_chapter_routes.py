from copy import deepcopy

import pytest

from catalog.services.retrieval import chapter_routes as routes
from .test_chapter_reading import cm, data, guard, Volume


def material(**options):
    original,_,assignment = data(**options)
    source = dict(original.source,asset="00000000-0000-0000-0000-000000000001",
                  rev="00000000-0000-0000-0000-000000000002")
    book = Volume(source,original.pages,original.headings)
    plan = book.plan(guard)
    slots = [[part["proof"],*old[1:]] for part,old in
             zip(plan["parts"],assignment["assignments"],strict=True)]
    atlas = cm.intervals(book,plan,dict(snapshot=book.snapshot,assignments=slots),guard)
    atlas["pointers"] = list(cm.pointers(book,atlas,guard))
    return book,atlas


def test_block_depends_on_context_number_and_title():
    book,atlas = material()
    groups,counts = routes.groups(book,atlas,guard)
    group, = groups
    assert not counts and not group["hits"]
    note, = group["notes"]
    notes = routes.notebook(book,atlas,guard)
    assert not notes.graph.collection(kind="reading_lead")
    uid, = notes.notes
    assert notes.notes[uid]==note["id"]
    assert notes.graph.nodes[uid]["publication_eligible"] is False
    assert {v[0] for v in notes.local(group["title"]["id"])} >= {uid,note["id"]}
    assert "待核" in notes.markdown([uid])
    for r in (note["marker"],note["context"],group["title"]):
        assert notes.graph.affected([r["id"]])=={uid,note["id"]}
        assert not routes.groups(book,atlas,guard,withdrawn=[r["id"]])[0]
    assert not routes.groups(book,atlas,guard,withdrawn=[note["id"]])[0]
    assert routes.groups(book,atlas,guard)[0]==groups


@pytest.mark.parametrize("options", [dict(duplicate=True),dict(wrong=True),
                                     dict(status="needs_structure_review")])
def test_uncertain_chapters_have_no_inbound_links(options):
    book,atlas = material(**options)
    groups,counts = routes.groups(book,atlas,guard)
    assert not groups and sum(counts.values())==1


def test_search_body_not_heading_or_source_and_revalidate_withdrawal():
    book,atlas = material()
    groups,_ = routes.groups(book,atlas,guard,"限制")
    result, = groups
    hit, = result["hits"]
    assert book.verify(hit["literal"])==["限制"]
    assert "限制" in book.verify(hit["context"])[0]
    for term in ("出处","作者","第二章"):
        assert not routes.groups(book,atlas,guard,term)[0]
    for ref in hit.values():
        assert not routes.groups(book,atlas,guard,"限制",withdrawn=[ref["id"]])[0]


def test_changed_ordinal_or_revision_or_unsafe_interval():
    book,atlas = material()
    other = deepcopy(atlas)
    other["pointers"][0]["source"]["segments"][0]["start"]+=1
    with pytest.raises(ValueError):
        routes.notebook(book,other,guard)
    with pytest.raises(ValueError):
        routes.notebook(book,dict(atlas,snapshot="old"),guard)
    run = atlas["runs"][-1]
    with pytest.raises(ValueError):
        list(routes.page_hits(book,dict(run,end=[4,999]),"限制",guard))
    with pytest.raises(ValueError):
        list(routes.page_hits(book,dict(run,flags=["structure_review"]),"限制",guard))

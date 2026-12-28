from types import SimpleNamespace

import pytest

from catalog.services.research import chapter_qualifiers as cq, source_neighbours as nearby
from .test_chapter_qualifiers import fixture, contents
from .test_chapter_threads import setup_chapter
from .test_academic_reading import guard


def test_different_interpretations_of_same_quote_show_all_uses_without_claiming_neighbour():
    args = setup_chapter()
    entries = contents(args)
    d = cq.build(*args, visible=entries)
    review = SimpleNamespace(book=args[0],entries=entries)
    group, = nearby.groups(d,guard)
    assert group["indices"] == [0,1,2] and group["claims"].keys() == entries.keys()
    assert not group["publication_eligible"] and not group["retrieval_eligible"]
    assert group["meaning"] == "unverified" and group["approval"] == "unreviewed"
    card, = nearby.cards(review,d,"",guard)
    assert "2 份释义" in card["kind"] and card["id"] == group["id"]
    assert [r[0]["id"] for r in card["evidence"][:3]] == [x["original"] for x in d.thread.rows[:3]]
    assert not list(nearby.cards(review,d,"才能监督",guard))
    assert list(nearby.cards(review,d,"如何分工",guard)) == [card]


@pytest.mark.parametrize("radius,indices", [(0,[1]), (1,[0,1,2]), (2,[0,1,2,3])])
def test_no_dependency_on_assigned_role_or_keyword(radius,indices):
    args = fixture("观察任务不同，分工也不同。家庭以外亦可如此。还需考虑时间。资料缺失。",
                   [dict(依据=["2"],限定=[]),dict(依据=["2"],限定=["1"])])
    entries = contents(args)
    d = cq.build(*args, visible=entries)
    group, = nearby.groups(d,guard,radius=radius)
    assert group["indices"] == indices and len(group["claims"]) == 2
    assert len(set(map(tuple,group["claims"].values()))) == 1
    review = SimpleNamespace(book=args[0],entries=entries)
    card, = nearby.cards(review,d,"",guard)
    assert "限定" in card["text"] and len(card["evidence"]) == 6
    assert all(args[0].verify(r) for r,_ in card["evidence"])


@pytest.mark.parametrize("what", ["source","unit","page","heading","window","focus"])
def test_reopening_a_removed_source_does_not_expose_other_context(what):
    args = setup_chapter()
    entries = contents(args)
    d = cq.build(*args,visible=entries)
    g, = nearby.groups(d,guard)
    withdrawn = dict(source=d.thread.rows[1]["original"],unit=next(iter(entries)),page="2",
                     heading=d.thread.rows[0]["heading"],window=g["id"],focus=next(iter(g["claims"].values()))[0])
    result = list(nearby.groups(d,guard,withdrawn={withdrawn[what]}))
    if what=="unit":
        assert len(result)==1 and result[0]["claims"].keys()==entries.keys()-{withdrawn[what]}
        assert result[0]["id"] != g["id"]
    else:
        assert not result


@pytest.mark.parametrize("what", ["book","snapshot","record","input","response","initial","initial_response","context"])
def test_stale_dossier_hides_window_until_rebuilt(what):
    args = setup_chapter()
    d = cq.build(*args, visible=contents(args))
    record = args[6][0]
    ids = dict(record["source"], book=args[0].source["edition"], snapshot=args[0].snapshot,
               record=record["id"], context=record["context"][0]["id"])
    assert list(nearby.groups(d,guard,withdrawn={"unrelated"}))
    assert not list(nearby.groups(d,guard,withdrawn={ids[what]}))


def test_join_preserves_each_basis_without_gluing_different_sections():
    def item(n, positions, *ids):
        return dict(anchor=n, id=str(n), indices=positions, claims=dict.fromkeys(ids))
    groups = [item(0,[0,1,2],"a"),item(1,[0,1,2,3],"b"),item(2,[0,1,2,3],"a"),
              item(3,[1,2,3],"c"),item(4,[4,5,6],"d")]
    first, second, third = nearby.compact(groups)
    assert first["claims"] == {"a":[0,2],"b":[1]}
    assert first["indices"] == [0,1,2,3] and second["centres"] == [3] and third["centres"]==[4]
    assert first["id"] != list(nearby.compact(groups[:2]))[0]["id"]
    assert list(nearby.compact([])) == []


def test_do_not_add_sixth_different_interpretation_to_a_card():
    groups = [dict(anchor=n, id=str(n), indices=[1,2,3], claims=dict.fromkeys(ids))
              for n,ids in enumerate(["abcd","e","f"],1)]
    first, second = nearby.compact(groups)
    assert first["centres"] == [1,2] and second["centres"] == [3]


@pytest.mark.parametrize("radius",[True,3,-1,"1"])
def test_reject_unbounded_expansion(radius):
    with pytest.raises(ValueError,match="invalid_radius"):
        list(nearby.groups(None,guard,radius=radius))

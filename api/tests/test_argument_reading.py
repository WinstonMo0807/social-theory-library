from copy import deepcopy

import pytest

from catalog.services.academic_links import MentionIndex
from catalog.services.retrieval import argument_reading as ar, scholarly_context as ctx
from tests.test_academic_reading import volume, guard


def guide(book):
    ix = MentionIndex({"entries": [
        dict(key=str(i), kind="concept", term=form, target=target)
        for i, (form, target) in enumerate([
            ("群体", "one"), ("群體", "one"), ("团体", "one"), ("团体", "two"),
            ("组织", "two")
        ])
    ]})
    return ctx.compile_guide(book, ix, ix.scan(book, guard), guard), ix


def test_keep_printed_margins_and_discontinuous_focus():
    v = volume("略" * 500 + "\n22", "甲乙丙丁", "不在原选区", "之前例外。", "\n", "越界")
    ref = v.evidence([(2, 1, 3), (4, 2, 4)])
    rows, blank = ar.surroundings(v, ref)
    assert blank == [5]
    assert [(role, v.verify(proof)) for role, proof in rows] == [
        ("before", ["略" * 337 + "\n22"]), ("before", ["甲"]),
        ("focus", ["乙丙", "例外"]), ("after", ["。"])]
    assert rows[2][1]["id"] == ref["id"]
    with pytest.raises(ValueError):
        ar.surroundings(volume(*(p.text for p in v.pages), rev="new"), ref)


def test_at_margin_boundary_only_current_page_is_needed():
    v = volume("前", "边"*340 + "中" + "边"*340, "后")
    rows, blank = ar.surroundings(v, v.evidence([(2, 340, 341)]))
    assert not blank and [len(v.verify(r)[0]) for _, r in rows] == [340, 1, 340]
    assert all(r["segments"][0]["page_number"] == 2 for _, r in rows)


def test_read_long_window_in_parts_without_replacing_the_whole_reference():
    book = volume(*[str(n) for n in range(32)])
    part, = book.plan(guard)["parts"]
    ref = book.evidence(part["ranges"])
    rows, gaps = ar.surroundings(book,ref)
    assert not gaps and rows == [("focus",ref)]
    seen = []
    def resolve(segment):
        seen.append(len(segment["segments"]))
        return dict(proof=segment["id"], source_status="available")
    assert ar.verify_reading(book,ref,resolve,guard) == [str(n) for n in range(32)]
    assert seen == [20,12] and ref["id"] == part["proof"]
    def stale(segment):
        value = resolve(segment)
        if len(segment["segments"]) < 20:
            value["source_status"] = "withdrawn"
        return value
    with pytest.raises(ValueError, match="wrong_reader_ref"):
        ar.verify_reading(book,ref,stale,guard)


def test_book_order_alias_not_homonym_and_no_self_reference():
    v = volume("群體仅限于某一阶段。", "所谓群体有几个含义。", "团体反例。组织反例。",
               "群体反例。群体有若干。参见群體。")
    lookup = ar.ArgumentIndex(v, *guide(v), guard)
    ref = v.evidence([(2, 2, 4)])
    found = list(lookup.destinations(ref, guard))
    assert [p for (p, _, _), _ in found] == [1, 4, 4]
    assert list(lookup.destinations(ref, guard, role="objection")) == [found[1]]
    link = lookup.read(ref, found[0])
    assert v.verify(link["reference"]) == ["群體仅限于某一阶段。"]
    assert link["matches"][0]["source"] == ["群体"]
    assert link["matches"][0]["word"] == "群體"
    assert any(m["text"] == "仅限于" for m in link["cues"])
    assert not link["retrieval_eligible"] and not link["publication_eligible"]
    for partial in (v.evidence([(2, 3, 5)]), v.evidence([(3, 0, 2)])):
        assert not list(lookup.destinations(partial, guard))
        with pytest.raises(ValueError):
            lookup.read(partial, found[0])


def test_literal_has_to_come_from_one_segment_and_only_finds_cued_sentences():
    v = volume("临时称呼。", "临时称呼无明显线索。", "修正临时称呼。", "临时称谓仅限于此。")
    lookup = ar.ArgumentIndex(v, *guide(v), guard)
    ref = v.evidence([(1, 0, 4)])
    assert not list(lookup.destinations(ref, guard))
    entry, = lookup.destinations(ref, guard, literal="临时称呼")
    link = lookup.read(ref, entry, literal="临时称呼")
    assert v.verify(link["reference"]) == ["修正临时称呼。"]
    for opts in ({"literal": "称谓"}, {"role": "unknown"}, {"literal": " "},
                 {"literal": "称" * 161}):
        with pytest.raises(ValueError):
            list(lookup.destinations(ref, guard, **opts))
    with pytest.raises(ValueError):
        lookup.read(ref, entry, literal="临时")
    with pytest.raises(ValueError):
        list(lookup.destinations(v.evidence([(1, 0, 2), (1, 2, 4)]), guard, literal="临时称呼"))
    def pause():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        list(lookup.destinations(ref, pause, literal="临时"))


@pytest.mark.parametrize("field", ["lexicon", "protocol", "classification", "source", "snapshot"])
def test_reject_changed_guide(field):
    v = volume("修正群体。")
    data, ix = guide(v)
    data = deepcopy(data)
    data[field] = "other"
    with pytest.raises(ValueError):
        ar.ArgumentIndex(v, data, ix, guard)


def test_outline_agrees_with_plan_and_does_not_certify_provisional_headings():
    v = volume("前言群体。所谓群体。", "新章。", headings=[
        dict(id="a", page=1, start=5, order=1, kind="observed", title="甲"),
        dict(id="b", page=1, start=5, order=2, kind="provisional", title="乙"),
        dict(id="c", page=2, start=0, order=3, kind="chapter", title="丙")])
    locate = ar.Outline(v).locate
    assert locate(1, 0, 5) == (None, "分节未定")
    assert locate(1, 2, 6)[0] is None and "跨分节" in locate(1, 2, 6)[1]
    assert "页眉推测" in locate(1, 5, 7)[1]
    for part in v.plan(guard)["parts"]:
        for span in part["ranges"]:
            assert locate(*span)[0] == part["group"]


def test_independent_cue_withdrawal_and_reverse_links():
    v = volume("群体仅限于此，参见第二章。团体反例。", "修正群體。")
    lookup = ar.ArgumentIndex(v, *guide(v), guard)
    graph = ar.passage_links(lookup, guard)
    cues = {r["role"]:r for r in graph.collection(kind="passage_cue")}
    assert {"condition", "note", "revision"} <= cues.keys()
    assert "objection" not in cues
    condition, note, revision = (cues[k] for k in ("condition","note","revision"))
    assert condition["parents"] == note["parents"] and condition["refs"][0] == note["refs"][0]
    assert condition["refs"][1] != note["refs"][1]
    assert not any(p["publication_eligible"] or p["retrieval_eligible"] for p in cues.values())
    for key in (note["refs"][1], note["parents"][0], note["refs"][0]):
        changed = ar.passage_links(lookup, guard, withdrawn=[key])
        assert graph.nodes.keys() - changed.nodes.keys() == graph.affected([key])
        assert revision["id"] in changed.nodes and note["id"] not in changed.nodes
        assert (condition["id"] in changed.nodes) == (key == note["refs"][1])
        assert not changed.backlinks(key)
    assert ar.passage_links(lookup, guard).nodes == graph.nodes

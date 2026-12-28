from copy import deepcopy
import pytest

from catalog.services.retrieval import ordered_routes as ext, ordered_wiki as wiki
from catalog.services.retrieval.reading_dependencies import ReadingDependencies
from .test_ordered_compilation import setup, bind, oc, guard
from .test_reading_routes import guide


def inputs():
    book,rows,packet,raw=setup()
    book.source["access"]="public"
    one=dict(raw,依据=["3"],限定=[],举例=[])
    two=dict(raw,释义="另一解释。",举例=[])
    record=bind(book,rows,packet,one,two)
    view=oc.project(book,[record])
    edition=book.source["edition"]
    old=dict(version=ext.routes.VERSION,edition=edition,revision=book.source["revision"],
             generation="g",snapshot=book.snapshot,documents={},positions={},paths=[],unavailable=[])
    def windows(proofs):
        return {p["id"]:dict(edition=edition,asset=p["asset"],revision=p["rev"],
                 anchor="a"+p["id"],segments=p["segments"]) for p in proofs}
    return book,record,view,old,windows


def test_no_extra_relation_for_single_whole_sentence_but_withdrawal_reaches_both_consumers():
    book,record,view,old,windows=inputs()
    a,b=record["entries"]
    uid,other=[e["unit"]["id"] for e in (a,b)]
    whole,=a["selected"]
    assert whole["ref"]==whole["parent"] and len(whole["ref"]["segments"])==2
    subject,=wiki.selected_dependencies(view,a)
    assert view.graph.nodes[subject]["kind"]=="引据"
    assert not [e for e in view.graph.backlinks(uid) if e["kind"]=="relation"]
    page=wiki.ReadingPage(book,[record],0,guard)
    all_rows=page.render()
    held=page.render([subject])
    assert [u for u,_ in held["draft"]["dependencies"]]==[other]
    assert page.blocks[uid] not in held["draft"]["content"]
    assert page.blocks[other] in held["draft"]["content"] and page.render()==all_rows
    data=ext.extend(book,[record],view,old,"g",windows,guard)
    assert not old["positions"] and not old["paths"]
    assert data==ext.extend(book,[record],view,data,"g",None,guard)
    index=ReadingDependencies(guide([data]),guard)
    assert index.impact([subject]).pages=={uid}
    assert index.impact([record["source"]["model"]]).pages=={uid,other}
    active=ReadingDependencies(guide([data],[subject]),guard)
    assert set(active.originals)=={other}
    assert whole["ref"]["id"] not in active.guide.positions


def test_direct_upgrade_retains_comparisons_and_only_resolves_missing_positions():
    book,record,view,old,windows=inputs()
    direct=ext.routes.source_paths(book,[record],view)
    source=next(iter(direct.values()))
    prior=ext.routes.compile_volume(book,[source],windows([source["source"]]),"g",guard)
    prior["paths"].append(dict(prior["paths"][0],edge="comparison",deps=["comparison"]))
    snapshot=deepcopy(prior)
    calls=[]
    def ask(proofs):
        calls.extend(p["id"] for p in proofs)
        return windows(proofs)
    new=ext.extend(book,[record],view,prior,"g",ask,guard)
    assert set(calls)==new["positions"].keys()-prior["positions"].keys()
    assert len(calls)==2 and prior==snapshot and new["paths"][-1]==prior["paths"][-1]
    assert prior["positions"].items()<=new["positions"].items()
    prior["paths"][0]["deps"].append("different")
    with pytest.raises(ValueError,match="changed_direct_path"):
        ext.extend(book,[record],view,prior,"g",ask,guard)


def test_missing_cross_page_anchor_and_changed_snapshot_fail_closed():
    book,record,view,old,_=inputs()
    with pytest.raises(ValueError,match="incomplete_coverage"):
        ext.extend(book,[record],view,old,"g",lambda _: {},guard)
    for key in ("generation","snapshot","revision","edition","version"):
        with pytest.raises(ValueError,match="changed_volume"):
            ext.extend(book,[record],view,dict(old,**{key:"other"}),"g",None,guard)


def test_reassigning_a_selection_cannot_create_an_excerpt_dependency():
    _,record,view,_,_=inputs()
    a,b=deepcopy(record["entries"])
    a["selected"]=b["selected"]
    with pytest.raises(ValueError,match="wrong_evidence"):
        wiki.selected_dependencies(view,a)

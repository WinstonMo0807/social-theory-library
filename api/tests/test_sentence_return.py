"""Only an approved intersecting hit can open an original sentence at its boundaries."""
from types import SimpleNamespace

import pytest

from catalog.services.academic_reading import Page, Volume, digest
from catalog.services.retrieval import sentence_return as sr


def fixture():
    texts=["首句。第二","句。第三句。"]
    book=Volume(dict(pages=2,work="work",edition="ed",asset="asset",rev="rev",revision="status"),
                [Page(i,str(i),str(i+1),t,digest(t)) for i,t in enumerate(texts,1)],[])
    line=SimpleNamespace(proof=book.evidence([(1,3,5),(2,0,2)]),flags=("physical_join",))
    loc=dict(segments=[dict(page_number=1,start=1,end=5)],anchor_id="k",reader_url="/reader/asset?anchor=k")
    return book,line,loc


def test_original_with_separate_page_coordinates():
    book,line,loc=fixture()
    view=sr.continuation(book,line,loc)
    assert view["evidence"]==line.proof and view["overlap"]==[1,3,5]
    assert [s["exact"] for s in view["segments"]]==["第二","句。"]
    assert view["segments"][1]["reader_url"]=="/reader/asset?page=2&revision=rev"
    assert view["origin"]==loc["reader_url"] and view["requires_review"] and view["status"]=="context_only"
    assert view["flags"]==["physical_join"]


def test_whole_or_disjoint_sentences_are_not_added():
    book,line,loc=fixture()
    for span in [[(1,1,3)],[(1,0,1)],[(2,0,2)]]:
        line.proof=book.evidence(span)
        assert sr.continuation(book,line,loc) is None
    line.proof=book.evidence([(1,0,3)])
    assert sr.continuation(book,line,loc)["overlap"]==[1,1,3]


@pytest.mark.parametrize("anchors",[[],["a","a"],[str(i) for i in range(9)],[""],"abc",[None]])
def test_refuse_unbounded_or_ambiguous_inputs(anchors):
    with pytest.raises(ValueError,match="invalid_selection"):
        sr.read(None,"ed",anchors,None,None,lambda:None)


def test_anonymous_refused_before_loading_book():
    with pytest.raises(ValueError,match="login_required"):
        sr.read(None,"ed",["k"],None,None,lambda:None)


@pytest.mark.parametrize("change",["scope","anchor","reading","unchanged"])
def test_final_verification_before_disclosure(monkeypatch,change):
    book,line,loc=fixture()
    atlas=dict(runs=[dict(start=[1,0],end=[2,6])],snapshot=book.snapshot,
               edition="ed",plan=digest(book.plan(lambda:None)))
    queue=dict(atlas=digest(atlas),snapshot=book.snapshot,
               runs=[dict(route=digest([vars(line)]),counts=dict(lines=1))])
    if change=="reading":
        queue["runs"][0]["route"]="old"
    monkeypatch.setattr(sr,"authorized_volume",lambda *a:book)
    monkeypatch.setattr(sr.reading_queue.cr,"lines",lambda *a:[line])
    binding=("a",["public"],{},{"k":loc})
    final={"scope":("b",*binding[1:]), "anchor":(*binding[:-1],{})}.get(change,binding)
    steps=iter([binding,final])
    monkeypatch.setattr(sr,"locate",lambda *a:next(steps))
    def read():
        return sr.read(None,"ed",["k"],atlas,queue,lambda:None)
    if change=="unchanged":
        assert read()["k"]==[sr.continuation(book,line,loc)]
    else:
        with pytest.raises(ValueError,match="changed_lines|source_changed"):
            read()

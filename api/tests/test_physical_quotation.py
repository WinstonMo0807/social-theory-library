from dataclasses import replace

import fitz
import pytest

from catalog.services.research import physical_quotation as pq
from .test_academic_reading import volume


def make_page(doc,text,rotation=0):
    page=doc.new_page(width=260,height=360)
    if text:
        page.insert_text((15,60),text,fontsize=11)
    page.set_rotation(rotation)
    return pq.Layer.from_page(page)


@pytest.mark.parametrize("rotation",[0,90,180,270])
def test_same_physical_page_offsets_even_for_repeated_terms(rotation):
    b=volume("word word")
    ref=b.evidence([(1,5,9)])
    with fitz.open() as doc:
        layer=make_page(doc,"word word",rotation)
    result=pq.locate(b,ref,0,layer)
    assert result["state"]=="exact" and result["start"]==5 and result["same_page_text"]
    x,y,r,t=result["boxes"][0]
    assert 0<=x<r<=1 and 0<=y<t<=1
    assert not result["visual_confirmation"] and result["semantic_acceptance"] is None
    with pytest.raises(ValueError):
        pq.locate(b,ref,0,replace(layer,page=2))


@pytest.mark.parametrize("src,pdf,state",[
    ("word","word and word","ambiguous"),("aa","aaaa","ambiguous"),
    ("text","unrelated","unresolved"),("word","","no_text_layer"),
    ("in justice","injustice","layout_only"),("“yes”",'"yes"',"typography_only"),
    ("sample","extra sample here","exact"),
])
def test_changed_revision_must_not_reuse_original_offsets(src,pdf,state):
    book=volume(src)
    ref=book.evidence([(1,0,len(src))])
    with fitz.open() as doc:
        layer=make_page(doc,pdf)
    result=pq.locate(book,ref,0,layer)
    assert not result["same_page_text"] and result["state"]==state
    assert bool(result["boxes"])==(state=="exact")
    if state=="exact":
        assert result["start"]==pdf.index(src)


def test_cross_page_revalidate_each_segment_and_detect_wrong_page_text():
    book=volume("start of","a sentence.")
    ref=book.evidence([(1,6,8),(2,0,1)])
    with fitz.open() as doc:
        a=make_page(doc,"start of")
        b=make_page(doc,"xxx")
    assert pq.locate(book,ref,0,a)["state"]=="exact"
    assert pq.locate(book,ref,1,b)["state"]=="unresolved"
    with pytest.raises(ValueError):
        pq.locate(book,ref,1,a)
    with pytest.raises(ValueError):
        pq.locate(book,ref,True,b)
    ref["segments"][0]["start"]=0
    with pytest.raises(ValueError):
        pq.locate(book,ref,1,b)

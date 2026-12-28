"""Proof membership is independent from the search index, including on rebuilt rows."""
from itertools import combinations
from types import SimpleNamespace
from pathlib import Path

import pytest

from catalog.services.academic_reading import Page, Volume, digest
from catalog.services.retrieval.sentence_windows import SentenceWindows


def make(texts, ranges):
    scope = dict(edition="ed",work="w",rev="r",revision="v",asset="a",access="public",scope="s")
    pages = [Page(n,str(n),str(n-1),t,digest(t)) for n,t in enumerate(texts,1)]
    book = Volume(dict(scope,pages=len(pages),text_hash=digest(texts)),pages,[])
    rows = [[str(i),n,a,b,"anchor",digest(pages[n-1].text[a:b]),"input"] for i,(n,a,b) in enumerate(ranges)]
    plan = dict(info=dict(source=scope,expected=len(rows),text_hash=digest(texts)),
                groups=[dict(rows=rows)],source_complete=True)
    return book, plan


def index(book,plan):
    return SentenceWindows(book,plan,lambda:None)


def test_overlapping_ranges_minimize_window_count_for_each_slice():
    ranges=[(1,a,b) for a,b in [(1,6),(0,3),(4,10),(8,9),(0,1),(2,4),(1,5),(6,8)]]
    book,plan=make(["abcdefghij"],ranges)
    engine=index(book,plan)
    for a,b in combinations(range(11),2):
        cover=engine.cover(book.evidence([(1,a,b)]))
        assert not cover.restored
        widths=[set(range(x,y)) for _,x,y in ranges]
        optimum=next(k for k in range(1,len(widths)+1) if any(
            set(range(a,b)) <= set.union(*group) for group in combinations(widths,k)))
        assert len(cover.windows)==optimum
        assert "".join(book.pages[n-1].text[x:y] for n,x,y,_ in cover.parts)==book.pages[0].text[a:b]


def test_restore_whitespace_only_with_page_and_retain_identity():
    texts=["头字𝄞  ","\n乙。后"]
    book,plan=make(texts,[(1,0,3),(2,1,4)])
    proof=book.evidence([(1,1,5),(2,0,3)])
    cover=index(book,plan).cover(proof)
    assert cover.parts==((1,1,3,"0"),(1,3,5,None),(2,0,1,None),(2,1,3,"1"))
    assert cover.restored==3 and cover.windows==("0","1")
    other,changed=make(texts,[(1,0,5),(2,0,4)])
    assert index(other,changed).cover(proof).restored==0
    assert other.verify(proof)==book.verify(proof)


@pytest.mark.parametrize("change",["source","count","duplicate","checksum","status","page","input"])
def test_stale_plan_or_page_is_refused(change):
    book,plan=make(["text"],[(1,0,1),(1,1,4)])
    rows=plan["groups"][0]["rows"]
    if change=="source":
        plan["info"]["source"]["revision"]="other"
    elif change=="count":
        plan["info"]["expected"]=3
    elif change=="duplicate":
        rows[0][0]=rows[1][0]
    elif change=="checksum":
        rows[0][5]=digest("m")
    elif change=="status":
        plan["source_complete"]=False
    elif change=="page":
        rows[0][1]=True
    else:
        plan["info"]["text_hash"]="stale"
    with pytest.raises(ValueError):
        index(book,plan)


def test_disjoint_proof_or_missing_text_cannot_be_merged():
    book,plan=make(["甲乙丙"," ","丁"],[(1,0,1),(1,2,3),(3,0,1)])
    engine=index(book,plan)
    for intervals in ([(1,0,3)],[(1,0,1),(1,2,3)],[(1,2,3),(3,0,1)],[(1,2,3),(2,0,1),(3,0,1)]):
        with pytest.raises(ValueError):
            engine.cover(book.evidence(intervals))
    proof=book.evidence([(1,0,1)])
    proof["segments"][0]["page_id"]="different"
    with pytest.raises(ValueError):
        engine.cover(proof)


def test_counts_cannot_promote_a_line_requiring_spaces(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from maintenance.reading_windows import summarize, validate
    book,plan=make(["ab cd","ef"],[(1,0,2),(1,3,5),(2,0,2)])
    lines=[SimpleNamespace(proof=book.evidence(spans),flags=("open_right",),signals=())
           for spans in [[(1,0,2)],[(1,0,5)],[(1,3,5),(2,0,2)]]]
    result=summarize(index(book,plan),lines,lambda:None)
    assert result["contained"]==1 and result["open_end_return"]==2 and result["restored"]==1
    row=dict(seal="fixed",windows=3,counts=result)
    validate(row,"fixed",3,3)
    result["contained"]+=1
    with pytest.raises(ValueError):
        validate(row,"fixed",3,3)

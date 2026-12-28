import pytest
from catalog.services.research import reading_attribution as ra,book_review
from catalog.services.academic_reading import digest
from .test_academic_reading import guard
from .test_chapter_lookups import prepare
from .test_reading_register import inputs


def sample():
    h = [dict(id="chapter",page=1,start=0,order=1,length=3,kind="chapter")]
    book,_,atlas,_ = prepare(["第一章乡村调查。答者说：“不是每家都去过。”"],h)
    return book,atlas["runs"][0]["title"]


def proposal(book,*spans):
    items = []
    for a,b in spans:
        e = book.evidence([(1,a,b)])
        parent = book.evidence([(1,0,8)])
        items.append(dict(role="supports",ref=e,parent=parent))
    return dict(unit=dict(voice="未明",suggested_voice="作者",speaker_verified=False,
                          publication_eligible=False,retrieval_eligible=False),selected=items)


@pytest.mark.parametrize("spans,kind,hold",[
    ([(0,3)],"heading",True),([(0,3),(3,7)],"part",False),
    ([(0,6)],"mixed",False),([(3,7)],"body",False)])
def test_heading_only_requires_all_actual_support_not_just_the_parent(spans,kind,hold):
    book,title = sample()
    e = proposal(book,*spans)
    p = e["selected"][0]["parent"]
    row = ra.inspect(book,e,{p["id"]:"论点"},title)
    assert row["reasons"]==[kind] and row["hold"]==hold
    assert not row["retrieval_eligible"] and row["voice"]=="未明"
    visible = ra.eligible({"one","unknown"},{"one":row,"private":row})
    assert visible==(set() if hold else {"one"})


@pytest.mark.parametrize("label,key",[("引述","reported"),("访谈","interview"),("注释","note")])
def test_machine_disagreement_is_not_grounds_for_dropping_the_original(label,key):
    book,title = sample()
    entry = proposal(book,(3,7))
    parent = entry["selected"][0]["parent"]["id"]
    result = ra.inspect(book,entry,{parent:label},title)
    assert key in result["reasons"] and not result["hold"]
    entry["unit"]["suggested_voice"]="受访者"
    assert key not in ra.inspect(book,entry,{parent:label},title)["reasons"]


def test_symbol_just_after_the_heading_is_not_ignorable():
    book,_,_,_ = prepare(["第一章∑。这里有足够的文字。"],[])
    entry = proposal(book,(0,4))
    parent = book.evidence([(1,0,4)])
    entry["selected"][0]["parent"]=parent
    result = ra.inspect(book,entry,{parent["id"]:"材料"},book.evidence([(1,0,3)]))
    assert not result["hold"] and "mixed" in result["reasons"]


def test_cannot_take_evidence_from_neighbouring_voice():
    book,title = sample()
    entry = proposal(book,(8,10))
    with pytest.raises(ValueError,match="outside_parent"):
        ra.inspect(book,entry,{},title)


def test_unaltered_ledger_and_verified_parents_are_required():
    book,_,part,records,fetch,_ = inputs()
    findings = ra.assess(book,part,records,fetch,guard)
    assert ra.totals(findings)["drafts"]==2
    original = digest(records)
    for item in findings.values():
        item["reasons"]=["reported"]
    view = book_review.EditionReview(book,records,findings,guard)
    cards = list(ra.cards(view,findings,"初读引述",guard))
    assert len(cards)==2 and all(book.verify(ref) for c in cards for ref,_ in c["evidence"])
    assert digest(records)==original
    records[0]["coverage"][0]["label"]="访谈"
    with pytest.raises(ValueError,match="changed_record"):
        ra.assess(book,part,records,fetch,guard)

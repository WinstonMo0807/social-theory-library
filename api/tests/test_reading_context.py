from copy import deepcopy
from dataclasses import replace
import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import reading_context as rc
from .test_academic_reading import volume
from .test_continuous_reading import family, answer
from .test_ordered_compilation import setup, bind, oc


def scenario(retry=False):
    # Repeated words on opposite sides of a cut. The second occurrence crosses pages.
    src=volume("但是仍需解释。除非"+"甲"*95+"除", "非特例。档案可比。"+"乙"*99+"除非有变。因此结论待核。")
    book=type(src)(dict(src.source,asset="00000000-0000-4000-8000-000000000001",
                        rev="00000000-0000-4000-8000-000000000002"),src.pages,[])
    _,_,rows=next(family(book))
    assert len(rows)==5
    first=oc.cr.request(book,rows,2,3,"m")
    packet=oc.Packet(0,0,2,3,first[0],digest("reply"),((rows[2].proof["id"],"论点"),))
    item=dict(setup()[3],依据=["1"],限定=[],举例=[])
    req=(oc.retry_request if retry else oc.request)(book,rows,2,3,"m")
    record=oc.bind(book,rows,packet,2,3,"m",answer(req,dict(判断=[item],待查="")))
    assert len(record["entries"])==1
    return book,rows,record


@pytest.mark.parametrize("retry",[False,True])
def test_cut_repeat_and_physical_page_boundary(retry):
    book,rows,r=scenario(retry)
    group=rc.inspect_record(book,rows,r)
    assert not any(group[k] for k in ("retrieval_eligible","speaker_verified","publication_eligible"))
    before,left,focus,right,after=group["lines"]
    assert (before["distance"],after["distance"])==(-2,2)
    assert {m["visibility"] for x in (before,after) for m in x["marks"]}=={"outside"}
    assert not focus["marks"] and not focus["unused"]
    matches=[m for m in left["marks"] if m["kind"]=="condition"]
    assert [m["visibility"] for m in matches]==["outside","background"]
    assert book.verify(matches[1]["ref"])==["除","非"]
    assert right["stop"]==100
    assert [m["visibility"] for m in right["marks"] if m["kind"]=="condition"]==["partial"]
    assert group==rc.inspect_record(book,rows,r)
    assert ("retry_of" in r["source"])==retry


def test_no_jump_or_title_as_argument():
    b,rows,r=scenario()
    assert all(x["distance"]!=-2 for x in rc.inspect_record(b,rows,r,rows[0].proof)["lines"])
    rows[-1]=replace(rows[-1],stream=5)
    assert all(x["distance"]!=2 for x in rc.inspect_record(b,rows,r)["lines"])
    rows[-2]=replace(rows[-2],stream=5)
    with pytest.raises(ValueError,match="wrong_context"):
        rc.inspect_record(b,rows,r)


def test_two_readings_do_not_share_credit_and_same_sentence_goes_to_existing_review():
    src=volume("受访者写道，档案齐备。另一种解释是人口外流。")
    book=type(src)(dict(src.source,asset="00000000-0000-4000-8000-000000000001",
                        rev="00000000-0000-4000-8000-000000000002"),src.pages,[])
    _,_,rows=next(family(book))
    handle=oc.cr.request(book,rows,0,2,"m")[0]
    packet=oc.Packet(0,0,0,2,handle,digest("reply"),tuple((row.proof["id"],"论点") for row in rows))
    first=dict(setup()[3],依据=["2"],限定=[],举例=[])
    second=dict(first,依据=["3"],释义="需要其他资料。",发言="未明")
    one=bind(book,rows,packet,first)
    both=bind(book,rows,packet,first,second)
    assert rc.inspect_record(book,rows,one) is None
    group=rc.inspect_record(book,rows,both)
    focus=group["lines"][0]
    assert focus["unused"]==[group["units"][1]]
    assert {m["visibility"] for m in focus["marks"]}=={"selectable"}
    assert {"speaker","reported"} <= {m["kind"] for m in focus["marks"]}
    assert rc.inspect_record(book,rows,both,withdrawn=[group["units"][0]]) is None


def test_rejected_proposals_do_not_hide_originals_or_bypass_withdrawal():
    book,rows,packet,item=setup()
    record=bind(book,rows,packet,dict(item,依据=[]))
    assert record["holds"] and not record["entries"]
    group=rc.inspect_record(book,rows,record)
    assert not group["units"] and [line["ref"] for line in group["lines"]]==[r.proof for r in rows]
    for k in (book.source["asset"],record["id"],record["source"]["response"],rows[-1].proof["id"]):
        assert rc.inspect_record(book,rows,record,withdrawn=[k]) is None


def test_tamper_or_withdrawal_fails_closed():
    b,rows,r=scenario(True)
    before=deepcopy(r)
    for x in (b.source["edition"], b.source["revision"], r["id"], r["source"]["initial_response"],
              r["source"]["retry_of"], r["source"]["input"], r["source"]["response"],
              rows[0].proof["id"],rows[-1].proof["id"], b.pages[-1].key):
        assert rc.inspect_record(b,rows,r,withdrawn=[x]) is None
    assert r==before
    for field in ("input","retry_of"):
        change=deepcopy(r)
        change["source"][field]="changed"
        with pytest.raises(ValueError,match="invalid_record"):
            rc.inspect_record(b,rows,change)
    change=dict(r,context=r["context"][:-1])
    change["id"]=digest({k:v for k,v in change.items() if k!="id"})
    with pytest.raises(ValueError,match="wrong_context"):
        rc.inspect_record(b,rows,change)

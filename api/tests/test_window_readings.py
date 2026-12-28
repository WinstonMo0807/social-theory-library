from copy import deepcopy
from unittest.mock import patch

import pytest

from catalog.services.research import window_readings as wr
from .test_ordered_routes import inputs
from .test_result_readings import case,guard


def setup_service(case):
    graph,state,actor,g,view,support,limit,lookup=case
    book=inputs()[0]
    v=view()
    reader=wr.WindowReadings(actor,g,v,graph,guard)
    return reader,book,support,limit,lookup


def test_crossing_a_window_reads_both_pages_without_promoting_a_hit(case):
    reader,book,s,q,lookup=setup_service(case)
    v=reader.view
    pid,=set(v.documents)-{s,q}
    ref=v.positions[pid]["proof"]
    kept=book.evidence([(2,0,2)])
    v.documents[pid]=dict(v.documents[pid],segments=kept["segments"])
    v.positions[pid]["whole"]=[]
    hits={pid:v.documents[pid],s:v.documents[s]}
    old=deepcopy(hits)
    with patch.object(wr.selections,"_read_pages",return_value=book) as pages:
        out=reader.follow(book.source,hits)
    assert list(out)==[pid,s] and hits==old and lookup.call_count==2
    assert out[pid]["selection"]==kept and out[pid]["originals"]=={pid:ref}
    assert out[pid]["matches"][pid]["relation"]=="inside_excerpt"
    assert len(out[pid]["return_pages"])==1 and len(out[pid]["pages"][pid])==2
    assert out[pid]["anchor"]==v.documents[pid]["anchor"] and pages.call_args.args[2]=={1,2}
    assert out[s]["mode"]=="source_followup" and set(out[s]["originals"])=={s,q}
    assert out[s]["units"][0]["evidence"][1]==dict(excerpt=q,role="qualifies",selected=False)
    assert out[s]["academic_acceptance"] is None and out[s]["publication"] is False


@pytest.mark.parametrize("case_name",["unknown","stale","other_edition","unavailable","hash",
                                       "hold","moved","too_many","empty"])
def test_no_partial_reply_on_restriction_or_changed_source(case,case_name):
    reader,book,s,q,lookup=setup_service(case)
    v=reader.view
    item=book.source.copy()
    hits={s:v.documents[s]}
    if case_name=="unknown":
        hits={"other":v.documents[s]}
    elif case_name=="stale":
        item["revision"]="old"
    elif case_name=="other_edition":
        item["edition"]="other"
    elif case_name=="unavailable":
        lookup.side_effect=lambda *a:{}
    elif case_name=="hash":
        v.documents[s]["segments"][0]["content_hash"]="old"
    elif case_name=="hold":
        case[1][:]=["pending",{q}]
    elif case_name=="moved":
        hits={s:v.documents[q]}
    elif case_name=="too_many":
        hits=dict.fromkeys(range(21),v.documents[s])
    elif case_name=="empty":
        hits={}
    with patch.object(wr.selections,"_read_pages",return_value=book) as read,pytest.raises(ValueError):
        reader.follow(item,hits)
    if case_name!="hash":
        read.assert_not_called()


def test_hold_between_reconstruction_and_followup(case):
    reader,book,s,q,lookup=setup_service(case)
    def withdraw(*a):
        case[1][:]=["pending",{q}]
        return book
    with patch.object(wr.selections,"_read_pages",side_effect=withdraw),pytest.raises(ValueError):
        reader.follow(book.source,{s:reader.view.documents[s]})


def test_do_not_credit_overlaps_as_full_quotes_or_double_count_a_draft():
    from maintenance.window_followup import counts
    uses={"support":{"one"},"limit":{"one"},"illustration":{"two","three"}}
    result=counts({"support"},set(uses),uses,{"limit"},{"limit"},{"support","illustration"})
    assert result==dict(excerpts=2,split=1,cross=1,questions=1,first=0,drafts=2,back_to_initial=1)
    result=counts(set(),{"support","limit"},uses,{"limit"},{"limit"},set())
    assert result==dict(excerpts=2,split=1,cross=1,questions=1,first=1,drafts=1,back_to_initial=0)
    assert not any(counts({"limit"},{"limit"},uses,{"limit"},{"limit"},{"limit"}).values())

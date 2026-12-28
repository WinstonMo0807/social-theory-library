from copy import deepcopy
from uuid import UUID

import pytest

from catalog.services.retrieval import citation_changes as cc, correction_wiki as cw, wiki_delivery as delivery
from .test_academic_reading import volume, digest


def test_local_edit_only_touches_surrounding_span_and_never_rebases_it():
    text = "甲乙丙丁"
    edits = cc.changes(text,"甲乙，丙丁")
    point, = edits
    assert point.before == (2,2) and point.after == (2,3)
    spans = [("a",0,2,"甲乙"),("b",2,4,"丙丁"),("c",1,3,"乙丙")]
    actual = cc.impacted(text,spans,edits,old=True)
    assert [e["changes"] for e in actual] == [(),(),(0,)]
    assert actual[1]["start"] == 2 and actual[2]["literal"] == digest("乙丙")
    assert point.touches(2,3,old=False)
    with pytest.raises(ValueError):
        cc.impacted(text, [("a",0,2,"甲丙")], edits,old=True)
    with pytest.raises(ValueError):
        cc.impacted(text, spans+spans, edits,old=True)


def test_deletions_at_edges_spaces_and_long_ocr():
    edits = cc.changes(" 前言\n甲乙","前言改甲乙")
    assert edits[0].whitespace and not edits[1].whitespace
    assert edits[0].after == (0,0)
    assert cc.samples(edits,"前言改甲乙")[0][0] == edits[1]
    assert cc.samples(cc.changes("甲",""),"") == []
    assert cc.changes("甲"*2100,"甲"*2100+"乙")[0].coarse
    with pytest.raises(ValueError):
        cc.changes("甲", "甲")


def test_current_spans_need_contemporaneous_anchors_on_the_same_page():
    a = str(UUID(int=1))
    book = volume("甲乙丙")
    book.source.update(asset=a,rev=a)
    loc = dict(work_id="w",edition_id="e",asset_id=a,document_revision_id=a,anchor_id=a,
               segments=[dict(start=0,end=3,page_number=1,exact="甲乙丙",content_hash=digest("甲乙丙"),
                              validation="verified_text")],exact="甲乙丙",content_hash=digest(["甲乙丙"]))
    edits = cc.changes("甲丁丙","甲乙丙")
    assert cw.anchors(book,1,edits,{a:loc})[0]["affected"] == [0]
    for bad in [dict(loc,content_hash=digest("甲乙丙")),dict(loc,document_revision_id="stale"),
                dict(loc,exact="甲丁丙"),dict(loc,segments=[])]:
        with pytest.raises(ValueError):
            cw.anchors(book,1,edits,{a:bad})


def plan():
    report = dict(old_witness="original",current_witness="active",page=2,old_length=4,current_length=4)
    edits = cc.changes("甲乙丙丁","甲戊丙丁")
    case = cw.comparison(report,cc.impacted("甲乙丙丁",[("a",0,2,"甲乙"),("b",2,4,"丙丁")],edits,old=True),
                         cc.impacted("甲戊丙丁",[("c",0,4,"甲戊丙丁")],edits,old=False),edits,"event","edition")
    assert len(case["direct"]) == 1 and len(case["prior"]) == 2 and len(case["active"]) == 1
    r = cw.render(case,[dict(a=0,b=4,link="https://books.winstonmo.com/reader/test",affected=[0])])
    first, second = r["versions"]
    assert not first["links"] and len(second["links"])==1 and r["linked"]==1
    assert not set(first["dependencies"]) & set(second["dependencies"])
    assert all(v not in str(r) for v in ("甲乙丙丁","甲戊丙丁"))
    return r


class Journal:
    def __init__(self):
        self.entries = {}

    def put(self,n,kind,value):
        assert self.entries.setdefault((n,kind),value)==value

    def read(self,n,kind):
        return self.entries.get((n,kind))


class Native:
    kb = "isolated"

    def __init__(self):
        self.rows = []
        self.interrupt = False

    def read(self):
        return deepcopy(self.rows[-1]) if self.rows else None

    def history(self,n):
        return dict(self.rows[n-1],page_id="page",edit_source="pipeline",editor_id="operator")

    def apply(self,spec,content,n):
        assert n==len(self.rows)
        self.rows.append(dict(spec,version=n+1,id="page",content=content,knowledge_base_id=self.kb,
                              last_editor_id="operator",last_edit_source="pipeline"))
        if self.interrupt:
            raise TimeoutError
        return self.read()


def start():
    p,local,remote = plan(),Journal(),Native()
    def advance():
        return delivery.advance(p,local,remote,lambda:digest([remote.kb,p]))
    return p,local,remote,advance


def test_reconstruct_after_service_commit_without_repeating_writes():
    p,j,r,next_step=start()
    for n in (1,2):
        r.interrupt=True
        with pytest.raises(TimeoutError):
            next_step()
        assert j.read(n,"intent") and not j.read(n,"verified")
        assert next_step()=="recovered" and j.read(n,"verified") and len(r.rows)==n
    assert next_step()==next_step()=="complete"
    assert len(r.rows)==2 and "content" not in str(j.entries)


@pytest.mark.parametrize("field,value",[
    ("last_edit_source","user"),("status","published"),("content","edited"),("page_metadata",{}),
    ("version",3),("knowledge_base_id","other"),("id","substitution"),("source_refs",["other"])])
def test_never_overwrite_a_manual_or_unrecognized_state(field,value):
    _,_,r,next_step=start()
    assert next_step()=="written"
    r.rows[-1][field]=value
    with pytest.raises(ValueError):
        next_step()
    assert len(r.rows)==1


def test_deleted_unowned_or_changed_history_stops():
    p,j,r,next_step=start()
    assert next_step()=="written"
    with pytest.raises(ValueError):
        delivery.advance(p,Journal(),r,lambda:digest([r.kb,p]))
    assert next_step()=="written"
    r.rows[0]["content"]="modified"
    with pytest.raises(ValueError):
        next_step()
    r.rows.clear()
    with pytest.raises(ValueError):
        next_step()
    assert not r.rows


def test_withdrawal_after_intent_and_before_write():
    p,j,r,_=start()
    states=iter([digest([r.kb,p])]*2 + ["withdrawn"])
    with pytest.raises(ValueError,match="authority_changed"):
        delivery.advance(p,j,r,lambda:next(states))
    assert not r.rows and j.read(1,"intent") and not j.read(1,"verified")
    for v in p["versions"]:
        v["retrieval_eligible"]=True
        with pytest.raises(ValueError, match="unavailable_plan"):
            delivery.advance(p,j,r,lambda:digest([r.kb,p]))

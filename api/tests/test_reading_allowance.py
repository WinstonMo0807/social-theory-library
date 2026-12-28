from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def trial(monkeypatch):
    root=Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from maintenance import reading_allowance
    return reading_allowance


def attempt(a,b,complete,packet="book"):
    return dict(packet=packet,a=a,b=b,complete=complete,handle=f"{packet}-{a}-{b}",
                tokens=111,ms=23,recovered=not complete)


def test_pairing_only_changes_the_two_program_versions(trial,monkeypatch):
    old = dict(costs="costs",figures=[3],code="original")
    latest = dict(old,code="current")
    study = dict(costs="costs",intervals=trial.key(old),code=["original","fixed","old"],
                 cases=[{"candidate":"same","baseline":{"uses":[["evidence","limits"]]}}])
    baseline = trial.key(study)
    monkeypatch.setattr(trial,"BASELINE",baseline)
    next_plan = dict(study,intervals=trial.key(latest),code=["current","fixed","new"])
    store = {baseline:study,trial.key(old):old,trial.key(latest):latest}
    def pair(**changes):
        return trial.pair_with_baseline(store.__getitem__,dict(next_plan,**changes))
    assert pair()==dict(next_plan,baseline=baseline)
    with pytest.raises(ValueError,match="changed_sample"):
        pair(cases=[dict(study["cases"][0],baseline={"uses":[["evidence","supports"]]})])
    with pytest.raises(ValueError,match="different_intervals"):
        pair(code=["current","changed","new"])
    latest["figures"]=[2]
    with pytest.raises(ValueError,match="different_intervals"):
        pair()


def test_nested_failure_keeps_cost_once(trial):
    data = [attempt(4,9,False),attempt(6,9,True),attempt(4,6,True),
            attempt(0,4,True),attempt(0,9,False),attempt(9,12,True)]
    cases = trial.disjoint(data)
    assert cases == [dict(original="book-0-9",packet="book",a=0,b=9,
                          attempts=5,original_ms=115,original_tokens=555)]
    assert trial.disjoint(data[::-1])==cases


@pytest.mark.parametrize("bad",["overlap","missing","other","duplicate","single","pending"])
def test_reject_ambiguous_or_missing_prior_coverage(trial,bad):
    data=[attempt(1,5,False),attempt(1,3,True),attempt(3,5,True)]
    if bad=="overlap": data.append(attempt(2,5,True))
    if bad=="missing": data.pop()
    if bad=="other": data[-1]["packet"]="other"
    if bad=="duplicate": data.append(data[2])
    if bad=="single": data.append(attempt(7,8,False))
    if bad=="pending": data[0]["recovered"]=False
    with pytest.raises(ValueError):
        trial.disjoint(data)


class Store(dict):
    def put(self,k,v):
        assert self.setdefault(k,v)==v


class Dummy:
    model=None
    calls=0
    maximum=4
    def __init__(self,store,status):
        self.store,self.status=store,status
        self.chapter_budget=SimpleNamespace(before_request=lambda n:None,after_receipt=lambda n:None)
    def ask(self,job,handle,prompt,body,schema,scope,limit):
        assert limit==1200 and job=="isolated-allowance-1"
        self.calls+=1
        self.model=SimpleNamespace(usage=Counter(calls=self.calls,tokens=120*self.calls,ms=7*self.calls))
        if self.status!="saved":
            raise ValueError(self.status)
        self.store.put(handle,dict(input=handle))
        return self.store[handle]


@pytest.mark.parametrize("status",["saved","incomplete generation"])
def test_no_resend_after_interruption(trial,status):
    store=Store()
    reader=Dummy(store,status)
    def ask(n,allow):
        return trial.examine(reader,store,lambda:None,(str(n),"x",{}, {},1200),allow)
    assert ask(1,False)==(None,None)
    for i in range(1,5):
        outcome,usage=ask(i,True)
        assert bool(outcome)==(status=="saved") and usage["cost"]==dict(calls=1,tokens=120,ms=7)
        assert ask(i,True)==(outcome,usage)
    assert ask(5,True)==(None,None)
    assert reader.calls==4


def test_other_error_is_not_truncation(trial):
    store=Store()
    with pytest.raises(ValueError,match="scope"):
        trial.examine(Dummy(store,"scope"),store,lambda:None,("a","x",{}, {},1200),True)
    assert not store


def test_cached_reply_without_cost_stays_unknown(trial):
    store=Store(a=dict(input="a"))
    reader=Dummy(store,"saved")
    answer,usage=trial.examine(reader,store,lambda:None,("a","x",{}, {},1200),True)
    assert answer==store["a"] and usage["cost"] is None and reader.calls==0


def test_allowance_keeps_source_and_does_not_forge_input(trial):
    from catalog.services.retrieval import ordered_compilation as oc
    book=SimpleNamespace(snapshot="snapshot")
    packet=SimpleNamespace(start=1,stop=5,receipt="prior")
    req=oc.cr.rv.call(book,trial.MODEL,["baseline"],"check",{"x":"text"},{"schema":1},770)
    local=SimpleNamespace(request=lambda *args:req,cr=oc.cr)
    new=trial.proposal(local,book,[],packet,1,5)
    assert new[0]!=req[0] and new[1:4]==req[1:4] and new[4]==1200
    original=dict(model=trial.MODEL,input=req[0],reply={},
                  request=trial.key([trial.MODEL,*req[1:]]))
    with pytest.raises(ValueError):
        oc.cr.rv.reply(new,trial.MODEL,original)


def test_recheck_clauses_cross_pages_and_disallow_production_reuse(trial):
    from dataclasses import replace
    from catalog.services.retrieval import ordered_compilation as oc
    from .test_ordered_compilation import setup
    book,rows,packet,item=setup()
    packet=replace(packet,handle=oc.cr.request(book,rows,0,len(rows),trial.MODEL)[0])
    fixed=oc.request
    req=trial.proposal(oc,book,rows,packet,0,len(rows))
    raw=dict(input=req[0],model=trial.MODEL,request=trial.key([trial.MODEL,*req[1:]]),
             reply=dict(判断=[item],待查=""))
    record=trial.validate_answer(oc,book,rows,packet,0,len(rows),req,raw)
    assert oc.request is fixed and record["source"]["input"]==req[0]
    assert not record["source"]["publication_eligible"] and not record["source"]["speaker_verified"]
    assert trial.describe([record])["sentences"]==3 and len(trial.describe([record])["uses"])==3
    with pytest.raises(ValueError):
        oc.bind(book,rows,packet,0,len(rows),trial.MODEL,raw)
    with pytest.raises(ValueError):
        trial.validate_answer(oc,book,rows,packet,0,len(rows),req,dict(raw,request="wrong"))
    assert oc.request is fixed

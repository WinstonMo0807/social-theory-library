"""Pairing, content seals, restart and false-link accounting. No external service."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re

import pytest

from catalog.services.research import argument_steps as steps


@pytest.fixture
def trial(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from books import argument_length
    return argument_length


def answers(t,case,pool,extra=False):
    gold = case[3]
    def ask(req):
        h,p,b,s,n = req
        ids = [k for k,_ in b["原文"]]
        roles = {ids[gold["test"]]:gold["role"],ids[2]:"限定"}
        if extra:
            roles.update({ids[4]:"举例",ids[7]:"反证"})
        if "待查编号" in b:
            reply = {k:dict(作用="待核" if extra and k==ids[4] else roles[k],
                            原意="原意",发言="作者",理由="理由") for k in b["待查编号"]}
        else:
            reply = dict(问题="问题",释义="释义",发言="作者",范围="",待查="",
                         逐句={k:roles.get(k,"无直接联系") for k in ids[1:]})
        pool[h] = dict(model=t.MODEL,input=h,request=t.key([t.MODEL,p,b,s,n]),reply=reply)
        return pool[h]
    return t.evaluate(case,ask)


def test_frozen_material_and_label_order(trial):
    t = trial
    doc = (Path(__file__).resolve().parents[2]/"docs/weknora/ARGUMENT_STEPS.md").read_text()
    numbered = re.findall(r"^\d+\. (.+)$",doc.split("延长组保留原四句",1)[1],re.M)
    assert tuple(numbered[:12])==t.FILLERS
    cases = list(t.short.cases())
    assert len(cases)==8
    for c in cases:
        def req(c):
            b,w,v,_ = c
            return steps.screen(b,w,t.MODEL,v)
        a,b = req(c),req(t.extend(c))
        assert a[0]!=b[0] and a[1]==b[1] and a[4]==b[4]==480
        assert set(b[2])=={"中心句","原文"}
        assert b[2]["中心句"]==a[2]["中心句"] and b[2]["原文"][:4]==a[2]["原文"]
        assert tuple(text for label,text in b[2]["原文"][4:])==t.FILLERS


def test_replay_only_complete_reference(trial):
    t = trial
    pool = {}
    cases = list(t.short.cases())
    results = [answers(t,c,pool) for c in cases]
    totals = Counter()
    for row in results:
        totals.update(row["checks"])
    obj = dict(plan="p",results=results,totals=dict(totals),synthetic=True,publication=False,
               academic_acceptance=None)
    h = t.key(obj)
    pool[h] = obj
    def replay():
        return t.replay(cases,"p",h,pool.get,lambda:None)
    assert replay()==results
    pool[h] = dict(obj,results=results[::-1])
    with pytest.raises(ValueError,match="changed_reference"):
        replay()
    pool[h] = obj
    pool.pop(results[-1]["receipts"][-1][0])
    with pytest.raises(ValueError,match="missing_reference_answer"):
        replay()
    assert t.replay(cases,"p",None,pool.get,lambda:None) is None


def test_keep_added_negatives_separate_from_original_labels(trial):
    t = trial
    for c in t.short.cases():
        old = answers(t,c,{})
        new = answers(t,t.extend(c),{},extra=True)
        counts = t.compare(old,new)
        assert counts["nominated"]==counts["expanded"]==2 and counts["retained"]==1
        assert counts["short_joint"]==counts["long_joint"]==1 and counts["added"]==12
        assert counts["lost"]==counts["gained"]==counts["screen_changed"]==counts["detail_changed"]==0
        swapped = deepcopy(new)
        swapped["rows"].reverse()
        with pytest.raises(ValueError,match="incomplete_pair"):
            t.compare(old,swapped)


def test_reserve_measured_headroom(trial):
    enough = dict(pressure="normal",memory=24*2**30-7680*2**20)
    assert trial.room_for_model(enough)
    for change in (dict(memory=0),dict(memory=None),dict(pressure="warning"),
                   dict(memory=enough["memory"]+1)):
        assert not trial.room_for_model(dict(enough,**change))

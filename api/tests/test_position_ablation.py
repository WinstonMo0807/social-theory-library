from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.retrieval import ordered_review as review


@pytest.fixture
def protocol(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/path))
    from contexts import position_ablation
    return position_ablation


def test_isolate_order_and_never_send_the_target(protocol):
    trials = list(protocol.jobs(review))
    assert len(trials)==12
    assert len({v[0] for *_,arms in trials for v in arms.values()})==36
    for _,_,mapping,expected,req,arms in trials:
        assert set(expected)=={"speaker","scope"}
        baseline = req[3]
        for arm in ("empty_last","fields_first"):
            assert req[1:3]==arms[arm][1:3] and req[4]==arms[arm][4]
            assert not expected.keys() & req[2].keys()
        shifted = deepcopy(arms["empty_last"][3])
        for name in protocol.FIELDS:
            vals = shifted["properties"][name]["enum"]
            assert vals==["1","2","无"]
            vals.insert(0,vals.pop())
        assert shifted==baseline
        front = arms["fields_first"][3]
        assert front["required"]==list(front["properties"]) and front["required"][:2]==list(protocol.FIELDS)
        assert front["properties"]==baseline["properties"]
        assert req==review.schedule(SimpleNamespace(snapshot=protocol.key(
            ["synthetic",review.VERSION,req[2]["正文"]])),protocol.MODEL,protocol.key(
            ["synthetic",review.VERSION,req[2]["正文"]]),req[2]["待查说法"],req[2]["正文"])[0]


def test_empty_absent_and_incomplete_have_different_scores(protocol):
    bare = dict(speaker="无",scope="无",voice="未明",stance="未明",grade="依据不足",roles={})
    rows = [("a",True,dict(speaker="2",scope="无"),dict(original=bare,other=dict(bare,speaker="2"))),
            ("b",False,dict(speaker="无",scope="1"),dict(original=bare,other=None))]
    score = protocol.count(rows)
    assert score["other"]["both_ok"]==1 and score["other"]["missing"]==1
    assert score["original"]["both_ok"]==0 and score["original"]["scope_absent_ok"]==1
    assert score["original"]["speaker_present_ok"]==0 and score["original"]["scope_present_ok"]==0


def test_truncation_is_not_a_fresh_request_on_reopen(protocol):
    class Store(dict):
        def put(self,k,v):
            assert self.setdefault(k,v)==v
    def noop(*args):
        pass
    def model(*args):
        reader.calls+=1
        raise ValueError("incomplete generation")
    reader = SimpleNamespace(store=Store(),ask=model,calls=0,maximum=0)
    budget = SimpleNamespace(before_request=noop,after_receipt=noop)
    req = next(protocol.jobs(review))[-1]["empty_last"]
    def run():
        return protocol.resolve(reader,budget,noop,"order",req)
    assert run()==(None,None)
    reader.maximum=4
    raw,cut = run()
    assert raw is None and cut and run()==(None,cut) and reader.calls==1
    reader.store[req[0]]={"stale":True}
    with pytest.raises(ValueError):
        run()

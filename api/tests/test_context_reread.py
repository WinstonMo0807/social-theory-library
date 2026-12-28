from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import context_reread as rr
from .test_ordered_compilation import oc, answer, setup, bind
from .test_reading_context import scenario


def example(**fields):
    unit = dict(setup()[3], 依据=["1"], 限定=[], 举例=[])
    return dict(unit, **fields)


def reply(request, *units):
    return answer(request, dict(判断=list(units), 待查=""))


@pytest.mark.parametrize("retry", [False, True])
def test_only_neighbours_change_on_both_sides(retry):
    b, rows, old = scenario(retry)
    snapshot = deepcopy(old)
    before = (oc.retry_request if retry else oc.request)(b, rows, 2, 3, "m")
    after, added = rr.prepare(b, rows, old)
    assert before[0] != after[0] and before[1] == after[1] and before[3:] == after[3:]
    l, r = ("".join(b.verify(added[k])) for k in ("前文","后文"))
    assert after[2] == dict(before[2], 前文=l+before[2]["前文"], 后文=before[2]["后文"]+r)
    assert after[2]["前文"] == "".join(b.verify(rows[1].proof))
    assert after[2]["后文"] == "".join(b.verify(rows[3].proof))
    assert old == snapshot
    with pytest.raises(ValueError, match="wrong_reply"):
        rr.bind(b, rows, old, reply(before, example()))
    with pytest.raises(ValueError, match="wrong_retry" if retry else "wrong_context"):
        rr.prepare(b, rows[:3]+[replace(rows[3],stream=8)], old)


def test_unchanged_source_skipped_and_changed_record_rejected():
    b, rows, packet, unit = setup()
    record = bind(b, rows, packet, unit)
    assert rr.prepare(b, rows, record) == (None, {})
    with pytest.raises(ValueError, match="already_complete"):
        rr.bind(b, rows, record, {})
    with pytest.raises(ValueError, match="invalid_record"):
        rr.prepare(b, rows, dict(record, holds=[[0,"fields"]]))


def test_aliases_do_not_turn_neighbours_into_evidence_or_admit_ambiguous_claims():
    b, rows, old = scenario()
    request, _ = rr.prepare(b, rows, old)
    changed = example(发言="被引学者",语气="不确定",范围="仅限近代")
    result = rr.bind(b, rows, old, reply(request,changed,example(依据=["2"]),changed))
    assert result["holds"] == [[1,"codes"],[2,"repeated"]]
    assert result["differences"][0]["fields"] == ["suggested_voice","stance","scope"]
    new = result["entries"][0]["unit"]
    assert new["voice"] == "未明" and new["approval"] == "unreviewed"
    assert not new["retrieval_eligible"] and not new["publication_eligible"] and not new["speaker_verified"]
    assert [e["ref"]["id"] for e in new["evidence"] if e["role"]=="supports"] == [rows[2].proof["id"]]
    assert rr.bind(b, rows, old, reply(request,example()))["differences"][0]["state"] == "same"
    many = rr.bind(b, rows, old, reply(request,changed,example()))
    assert many["differences"][0]["state"] == "multiple" and not many["differences"][0]["fields"]
    assert rr.bind(b, rows, old, reply(request))["differences"][0]["state"] == "absent_basis"


def test_multiple_positions_and_reordered_groups_do_not_create_false_changes():
    b, rows, packet, first = setup()
    second = dict(first, 依据=["3"], 限定=[], 举例=[])
    old = bind(b,rows,packet,first,second)["entries"]
    reverse = bind(b,rows,packet,second,first)["entries"]
    assert [d["state"] for d in rr.differences(old,reverse)] == ["same","same"]
    other = dict(first, 限定=[], 反证=["1"])
    changes = list(rr.differences(old,bind(b,rows,packet,other)["entries"]))
    assert {d["state"] for d in changes} == {"changed","absent_basis"}
    assert ["roles"] in [d["fields"] for d in changes]


def test_no_previous_proposal_can_recover_and_withdrawals_stop_replay():
    b, rows, old = scenario(True)
    pkt = oc.Packet(0,0,2,3,old["source"]["initial"],old["source"]["initial_response"],
                    ((rows[2].proof["id"],"论点"),))
    record = oc.bind(b, rows, pkt, 2, 3, "m", reply(oc.retry_request(b,rows,2,3,"m"),example(依据=[])))
    request, added = rr.prepare(b, rows, record)
    raw = reply(request, example())
    result = rr.bind(b, rows, record, raw)
    assert not record["entries"] and result["differences"][0]["state"]=="added_basis"
    binding = dict(record=record["id"], input=request[0], response=digest(raw), comparison=result["id"],
                   state="compared", added={k:v["id"] for k,v in added.items()})
    fetch = lambda uid, stamp: raw
    assert rr.reopen(b,rows,record,binding,fetch) == result
    for dep in [*result["dependencies"],result["id"]]:
        with pytest.raises(ValueError):
            rr.reopen(b,rows,record,binding,fetch,withdrawn=[dep])
    for field in ("record","input","response","comparison","added","state"):
        with pytest.raises(ValueError):
            rr.reopen(b,rows,record,dict(binding,**{field:"other"}),fetch)
    with pytest.raises(ValueError,match="wrong_comparison"):
        rr.reopen(b,rows,record,binding,lambda *args: reply(request,example(语气="不确定")))


def test_use_existing_backlinks_only_for_real_shared_text_and_visible_drafts():
    from catalog.services.research.context_backlinks import cited_elsewhere
    b, rows, record = scenario()
    _, added = rr.prepare(b, rows, record)
    req = oc.request(b,rows,1,2,"m")
    initial = oc.cr.request(b,rows,1,2,"m")
    packet = oc.Packet(0,0,1,2,initial[0],digest("other"),((rows[1].proof["id"],"论点"),))
    other = oc.bind(b,rows,packet,1,2,"m",reply(req,example(),example(语气="不确定")))
    assert len(other["entries"]) == 2
    view = oc.project(b,[other,record])
    links = cited_elsewhere(b,view,record,added)
    assert {s["unit"] for s in links} == {x["unit"]["id"] for x in other["entries"]}
    assert all(s["side"]=="前文" and s["hits"][0]["overlap"]==added["前文"] for s in links)
    assert all(len(s["hits"])==1 and s["hits"][0]["ref"]==rows[1].proof for s in links)
    reduced = oc.project(b,[other,record],withdrawn=[links[0]["unit"]])
    assert cited_elsewhere(b,reduced,record,added) == links[1:]
    removed = oc.project(b,[other,record],withdrawn=[other["id"]])
    assert not cited_elsewhere(b,removed,record,added)
    assert not cited_elsewhere(b,view,record,{"后文":added["后文"]})
    with pytest.raises(ValueError):
        cited_elsewhere(b,view,record,{"前文":added["后文"]})


@pytest.fixture
def worker(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root/"apps/stl-operations-macos"))
    monkeypatch.syspath_prepend(str(root/"evals/weknora"))
    from contexts import reread
    return reread


@pytest.mark.parametrize("outcome", ["complete","incomplete","paused","busy"])
def test_pause_failure_restart_and_desk(worker,outcome):
    import ordered_units_desk as ui
    b,rows,r = scenario()
    request,added = rr.prepare(b,rows,r)
    items = {}
    store = SimpleNamespace(get=items.get,put=items.__setitem__)
    reader = SimpleNamespace(store=store,check=lambda:None,calls=0,maximum=0)
    budget = SimpleNamespace(before_request=lambda _:None,after_receipt=lambda _:None)
    def ask(job, handle, *args):
        if handle in items:
            return items[handle]
        reader.calls += 1
        if outcome=="incomplete":
            raise ValueError("incomplete generation")
        if outcome=="busy":
            raise InterruptedError("pressure")
        items[handle] = reply(request, example(语气="不确定"))
        if outcome=="paused":
            raise InterruptedError("saved")
        return items[handle]
    reader.ask = ask
    def run():
        return worker.resolve(reader,budget,lambda:None,b,rows,r,request,added,set())
    first = run()
    assert first["state"]=="pending" and reader.calls==0 and not items
    reader.maximum = 1
    if outcome in ("busy","paused"):
        with pytest.raises(InterruptedError):
            run()
        assert bool(items)==(outcome=="paused")
        if outcome=="busy":
            return
    current = run()
    assert current==run() and reader.calls==1
    out = rr.reopen(b,rows,r,current,lambda k,*a:items[k])
    card = ui.reread_card(b,"书",r,current,out,added)
    assert "原稿1" in card["text"]
    if outcome=="incomplete":
        assert out is None and "生成不完整" in card["kind"] and "补读1" not in card["text"]
    else:
        assert "补读1" in card["text"] and "有差异" in card["text"]
        no_claim = rr.bind(b,rows,r,reply(request))
        with pytest.raises(ValueError,match="different_comparison"):
            ui.reread_card(b,"书",r,current,no_claim,added)
        alternate = dict(current,response=no_claim["source"]["response"],comparison=no_claim["id"])
        no_card = ui.reread_card(b,"书",r,alternate,no_claim,added)
        assert "已收到补读回答" in no_card["kind"] and "补读未形成可核释义" in no_card["text"]
    def state(row):
        return dict(preview="a",plan="p",model="m",code=[],books={"ed":{r["id"]:row}})
    worker.reconcile(state(first),state(current))
    with pytest.raises(ValueError):
        worker.reconcile(state(current),state(first))

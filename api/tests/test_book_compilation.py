from copy import deepcopy
from pathlib import Path

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import book_compilation as bc
from .test_academic_reading import guard
from .test_chapter_threads import setup_chapter
from .test_continuous_reading import answer
from .test_reading_progress import source

oc = bc.oc


def prepare():
    b,plan,atlas,queue,ledger,_,records,load,_,_ = setup_chapter()
    history = dict(snapshot=b.snapshot, visited=[],
                   counts=dict(visited=0,blocked=0,touched=0,eligible=0,partial=0))
    raw = {k:load(k,v) for k,v in ledger["replies"].items()}
    return (b,plan,atlas,queue,history),raw,records


def test_child_coverage_is_counted_once_and_partial_parents_cannot_close_a_chapter():
    args, raw, records = prepare()
    _,_,atlas,queue,history = args
    first = queue["runs"][0]["packets"][0]["input"]
    ledger = bc.rp.project(queue,atlas,history,{first:digest(raw[first])})
    index = bc.summarize(atlas,queue,ledger,records)
    group = bc.select(index)
    assert group["root"]==0 and group["runs"]==[0,1] and group["stage"]=="first"
    assert "unread_section" in group["issues"]
    assert group["counts"]["first"]==3 and group["counts"]["second"]==1
    assert group["counts"]["drafts"]==2
    assert index["runs"][0]["gaps"]==[["second",0,0,2]]
    assert index["runs"][1]["gaps"]==[["first",0,0,3]]
    for root in (1,-1,True,8):
        with pytest.raises(ValueError):
            bc.select(index,root)
    with pytest.raises(ValueError,match="overlap"):
        bc.summarize(atlas,queue,ledger,records*2)
    with pytest.raises(ValueError,match="stale_second"):
        bc.summarize(atlas,queue,bc.rp.project(queue,atlas,history,{}),records)


def test_recovery_on_both_passes_never_changes_the_next_chapter_and_incomplete_evidence_is_retained():
    args, raw, _ = prepare()
    b,plan,atlas,queue,history = args
    original = bc.rp.project(queue,atlas,history,{})
    group = bc.select(bc.summarize(atlas,queue,original,[]),0)
    observed = {}
    allowed = {p["input"] for i in (0,1) for p in queue["runs"][i]["packets"]}
    def fetch(k,stamp):
        assert digest(observed[k])==stamp
        return observed[k]
    def first(req,expected=None):
        k = req[0]
        assert k in allowed
        if expected is None:
            observed[k]=raw[k]
        return observed[k]
    def second(rows,packet,a,z):
        assert packet.run in (0,1)
        req = oc.request(b,rows,a,z,"m")
        key = req[0]
        if key not in observed:
            observed[key]=answer(req,dict(判断=[],待查="限定待补查"))
        yield oc.bind(b,rows,packet,a,z,"m",observed[key])
    ledger,records,index = bc.advance(*args,original,[],group,guard,first,second)
    assert ledger["replies"].keys()==allowed and not original["replies"]
    assert index["groups"][0]["stage"]=="review" and not index["groups"][0]["counts"]["drafts"]
    assert index["groups"][0]["counts"]["notes"] and bc.select(index)["root"]==2
    assert index["counts"]["lines"]==index["counts"]["second"]+index["counts"]["need_first"]
    entry=bc.edition_entry(b,ledger,records)
    rebuilt,_,reread=bc.replay(*args,ledger,entry,fetch,guard)
    assert records==rebuilt and index==reread
    before = deepcopy(observed)
    assert bc.advance(*args,ledger,records,bc.select(index,0),guard,first,second)==(ledger,records,index)
    assert observed==before
    with pytest.raises(ValueError,match="changed_selection"):
        bc.advance(*args,ledger,records,group,guard,first,second)
    with pytest.raises(ValueError,match="lost_record"):
        bc.advance(*args,ledger,records,bc.select(index,0),guard,first,lambda *args:[])
    altered = deepcopy(entry)
    altered["bindings"][0][4]="f"*64
    with pytest.raises(AssertionError):
        bc.replay(*args,ledger,altered,fetch,guard)


def test_new_raw_answer_must_actually_belong_to_requested_packet():
    args, raw, _ = prepare()
    _,_,atlas,queue,history = args
    ledger = bc.rp.project(queue,atlas,history,{})
    group = bc.select(bc.summarize(atlas,queue,ledger,[]),0)
    other = queue["runs"][2]["packets"][0]["input"]
    with pytest.raises(ValueError,match="missing_record"):
        bc.advance(*args,ledger,[],group,guard,lambda req:raw[other],lambda *args:[])
    assert not ledger["replies"]


def test_unassigned_text_is_still_eligible_and_not_labelled_a_chapter():
    b,p,atlas,queue,history,_ = source()
    ledger = bc.rp.project(queue,atlas,history,{})
    data = bc.summarize(atlas,queue,ledger,[])
    assert data["counts"]["groups"]==1 and not data["counts"]["chapters"]
    assert bc.select(data)["stage"]=="first" and "outside_chapter" in bc.select(data)["issues"]
    assert list(bc.intervals(4,10,[(6,7),(8,10)]))==[[4,6],[7,8]]
    for pair in ((3,5),(9,11),(4,4)):
        with pytest.raises(ValueError):
            list(bc.intervals(4,10,[pair]))


def test_view_links_first_remaining_second_reading_even_after_an_island(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import ordered_desk as ui
    args,raw,records=prepare()
    b,p,atlas,queue,history=args
    ledger=bc.rp.project(queue,atlas,history,{k:digest(v) for k,v in raw.items()})
    data=bc.summarize(atlas,queue,ledger,records)
    rows=bc.rp.rq.reopen(b,p,atlas,queue,0,"m",guard)
    proofs=[]
    text=ui.reading_detail(data,0,b,rows,proofs)
    assert "二读 1 / 3 句" in text and "章内共 2 个区间" in text and "二读 1 / 6 句" in text
    assert [p["exact"] for p in proofs]==b.verify(rows[0].proof)
    assert [p["role"] for p in proofs]==["下一处待二读"]


class MemoryArchive:
    def __init__(self):
        self.items={}

    def get(self,k):
        return self.items.get(k)

    def put(self,k,body):
        assert self.items.setdefault(k,body)==body

    def step(self,job,k,fn,current):
        current()
        if k not in self.items:
            body=fn()
            current()
            self.put(k,body)
        return self.get(k)


def test_journal_shares_old_answers_and_preserves_only_explicit_references():
    from catalog.services.research import compilation_receipts as cr
    store=MemoryArchive()
    branch=cr.Branch(store)
    old=dict(input="old",reply=1)
    new=dict(input="new",reply=2)
    store.put("old",old)
    branch.put("old",old)
    assert not store.get(cr.private_key("old"))
    assert branch.step("reader","new",lambda:new,guard)==new
    assert branch.step("reader","new",lambda:pytest.fail("should reuse"),guard)==new
    assert not store.get("new") and branch.get("new")==new
    branch.put("split",dict(issue="incomplete"))
    assert not store.get("split") and branch.get("split")==dict(issue="incomplete")
    ledger=dict(replies={"old":digest(old)})
    row=branch.register(ledger,dict(bindings=[["old",0,1,"new",digest(new),"entry"]]))
    assert row["private"]==["new"]
    fetch=lambda key,stamp: store.get(key)
    read=cr.bound(fetch,ledger,row)
    assert read("new",digest(new))==new and read("old",digest(old))==old
    with pytest.raises(ValueError,match="foreign_answer"):
        cr.bound(fetch,ledger,dict(row,private=["split"]))
    with pytest.raises(ValueError,match="changed_receipt"):
        read("new",digest(old))
    store.put("new",dict(input="new",reply=3))
    with pytest.raises(ValueError,match="conflicting_answer"):
        branch.get("new")


def test_serial_controller_recovers_mid_chapter_without_advancing_legacy(monkeypatch):
    from catalog.services.research import compilation_receipts as cr
    root=Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root/"apps/stl-operations-macos"))
    monkeypatch.syspath_prepend(str(root/"evals/weknora"))
    from books import compile_book as runner
    args,eligible,_=prepare()
    b,plan,atlas,queue,history=args
    original=bc.rp.project(queue,atlas,history,{})
    group=bc.select(bc.summarize(atlas,queue,original,[]),0)
    store=MemoryArchive()
    sent=[]
    class LocalReader:
        def __init__(self,check,archive,batches):
            self.store,self.check,self.maximum,self.calls=archive,check,4*batches,0
        def ask(self,job,key,prompt,data,shape,authorize,limit):
            def generate():
                assert key not in sent and self.calls < self.maximum
                sent.append(key)
                self.calls+=1
                if key in eligible:
                    return eligible[key]
                return answer((key,prompt,data,shape,limit),dict(判断=[],待查="条件待核"))
            return self.store.step(job,key,generate,authorize)
        def finish(self):
            pass
    class Budget:
        stopped=False
        def before_request(self,n):
            pass
        def after_receipt(self,n):
            if not self.stopped and n==3:
                self.stopped=True
                raise InterruptedError("pause after first second reading")
    budget=Budget()
    import d2_ordered_units
    monkeypatch.setattr(d2_ordered_units,"MODEL","m")
    monkeypatch.setattr(runner,"MODEL","m")
    monkeypatch.setattr(runner,"Reader",LocalReader)
    def resume(batches):
        return runner.run_group(cr.Branch(store),guard,budget,guard,*args,original,[],group,batches)
    with pytest.raises(InterruptedError):
        resume(1)
    assert len(sent)==3 and not original["replies"]
    partial=resume(0)
    assert len(sent)==3 and partial[-1]["groups"][0]["counts"]["second"]==3
    updated,records,state=resume(1)
    assert len(sent)==4 and state["groups"][0]["stage"]=="review"
    assert state["groups"][1]["counts"]["first"]==0
    assert all(store.get(k) is None for k in sent)
    row=cr.Branch(store).register(updated,bc.edition_entry(b,updated,records))
    raw=cr.bound(runner.fetcher(store),updated,row)
    assert bc.replay(*args,updated,row,raw,guard)[2]==state
    assert resume(0)==(updated,records,state)

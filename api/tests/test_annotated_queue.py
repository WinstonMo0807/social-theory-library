"""The annotated subset may be smaller than today's book. Never promote later notes."""
from dataclasses import replace

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import annotated_queue as aq, worksheet_evidence as notes
from catalog.services.research.annotated_holds import AnnotatedHolds
from .test_book_knowledge import working, drain
from .test_ordered_routes import inputs, guard
from .test_ordered_wiki import Journal, Native, send


def bundle(thin=False):
    book,record,_,_,_=inputs()
    graph,_,state=working()
    drain(graph)
    group,sheet=next(iter(graph.task.pages.items()))
    labels={p["id"]:p["label"] for p in record["coverage"]}
    findings={e["unit"]["id"]:dict(notes.attribution.inspect(book,e,labels,None),
                                   record=record["id"],section=1) for e in record["entries"]}
    units=list(sheet.blocks)
    selected=set(units[:1] if thin else units)
    args=(book,[record],sheet,findings,selected,guard)
    page=notes.project(*args).page
    bound=AnnotatedHolds(*args,guard,expected=digest(page))
    journal,native=Journal(),Native()
    assert send(native,journal,page)=="written"
    pin=aq.Destination(digest(native.kb),1,digest(journal.read(1,"verified")),digest(page))
    return graph,state,group,bound,pin,journal,native


def test_bounded_annotated_subset_can_only_reopen_after_evidence_checks():
    graph,state,key,view,pin,j,n=bundle(True)
    q=aq.AnnotatedQueue(graph.task,[(view,pin)],guard)
    original=q.prepared(key)
    assert original.page==view.original.page
    a,b=graph.task.pages[key].blocks
    assert set(original.scope)=={a}
    def send_next():
        return q.deliver(lambda k:(j,n),guard)
    assert send_next()==((key,"complete"),)
    state[:]=["b",{b}]
    assert send_next()==() and not q.pending
    drain(graph)
    state[:]=["c",{a}]
    assert send_next()==() and q.pending=={key}
    with pytest.raises(ValueError,match="pending_recheck"):
        q.prepared(key)
    drain(graph)
    assert send_next()==((key,"written"),)
    assert "https://" not in n.read()["content"] and not q.prepared(key).scope
    state[:]=["d",set()]
    assert send_next()==()
    with pytest.raises(ValueError,match="unverified"):
        graph.task.refresh(lambda page:False,guard,limit=2)
    assert not q.ready(key) and send_next()==()
    drain(graph)
    assert send_next()==((key,"written"),)
    assert n.read()["content"]==n.rows[0]["content"] and len(n.rows)==3


def test_lost_ack_then_other_authority_and_repeat_does_not_resend():
    graph,state,key,view,pin,j,n=bundle()
    one,two=view.original.scope
    state[:]=["b",{one}]
    graph.task.sync()
    drain(graph)
    n.interrupt=True
    q=aq.AnnotatedQueue(graph.task,[(view,pin)],guard)
    with pytest.raises(TimeoutError):
        q.deliver(lambda k:(j,n),guard)
    assert len(n.rows)==2 and not j.read(2,"verified") and key in q.pending
    state[:]=["c",{two}]
    graph.task.sync()
    drain(graph)
    n.interrupt=False
    for expected in ("written","complete"):
        q=aq.AnnotatedQueue(graph.task,[(view,pin)],guard)
        assert q.deliver(lambda k:(j,n),guard)==((key,expected),)
        assert q.prepared(key).scope.keys()=={one}
        assert len(n.rows)==3 and all(j.read(i,"verified") for i in (1,2,3))


def test_annotation_only_change_keeps_the_independent_interpretation():
    graph,state,key,view,pin,j,n=bundle()
    q=aq.AnnotatedQueue(graph.task,[(view,pin)],guard)
    q.deliver(lambda k:(j,n),guard)
    a,b=view.original.scope
    state[:]=["new",{view.original.scope[a]["id"]}]
    assert q.ready(key) and q.pending=={key}
    assert set(graph.task.readings.pages)=={a,b}
    assert q.prepared(key).scope.keys()=={b}
    assert q.deliver(lambda k:(j,n),guard)==((key,"written"),)


@pytest.mark.parametrize("fault",["scope","kb","missing","audit","later","revision","repeated","unbound",
                                 "manual","absent","changed","holding","secret","bad_limit","ack"])
def test_refuses_mixed_sources_and_never_recreates_or_overwrites(fault):
    graph,state,group,view,pin,j,n=bundle()
    bindings=[(view,pin)]
    if fault=="scope": view.inputs[0].source["access"]="private"
    if fault=="kb": n.kb="different"
    if fault=="missing": n.rows.clear()
    if fault=="audit": j.entries.clear()
    if fault=="later": n.rows[0]["content"]+="edited"
    if fault=="revision": bindings=[(view,replace(pin,version=True))]
    if fault=="ack": bindings=[(view,replace(pin,acknowledgement="bad"))]
    if fault=="repeated": bindings*=2
    if fault=="unbound": bindings=[]
    if fault=="manual": n.rows[0]["last_edit_source"]="user"
    if fault=="absent": graph.task.pages.clear()
    if fault=="changed": view.original.page["draft"]["content"]+="edited"
    count=len(n.rows)
    def open_one(k):
        if fault=="holding": state[:]=["new",{next(iter(view.uses))}]
        return j,n
    def access():
        if fault=="secret": raise PermissionError()
    with pytest.raises((ValueError,PermissionError)):
        q=aq.AnnotatedQueue(graph.task,bindings,access)
        q.deliver(open_one,guard,limit=True if fault=="bad_limit" else 1)
    assert len(n.rows)==count and j.read(2,"intent") is None


def test_changed_authority_after_write_never_confirms_the_stale_reply():
    graph,state,key,view,pin,j,n=bundle()
    a,b=view.original.scope
    state[:]=["held-a",{a}]
    graph.task.sync()
    drain(graph)
    q=aq.AnnotatedQueue(graph.task,[(view,pin)],guard)
    apply=n.apply
    def move(*args):
        reply=apply(*args)
        state[:]=["held-b",{b}]
        return reply
    n.apply=move
    with pytest.raises(ValueError,match="changed_before_delivery"):
        q.deliver(lambda k:(j,n),guard)
    assert key in q.pending and j.read(2,"verified") is None
    assert not q.ready(key)
    assert not graph.task.readings.get(a) and not graph.task.readings.get(b)
    n.apply=apply
    drain(graph)
    assert q.deliver(lambda k:(j,n),guard)==((key,"written"),)
    assert j.read(2,"verified") and j.read(3,"verified")
    assert len(n.rows)==3 and q.prepared(key).scope.keys()=={a}


def test_changed_historical_content_is_not_replaced_by_restore():
    graph,state,key,view,pin,j,n=bundle()
    q=aq.AnnotatedQueue(graph.task,[(view,pin)],guard)
    q.deliver(lambda k:(j,n),guard)
    state[:]=["article",{next(iter(view.uses))}]
    q.sync()
    drain(graph)
    q.deliver(lambda k:(j,n),guard)
    assert not q.prepared(key).scope
    state[:]=["clear",set()]
    q.sync()
    drain(graph)
    n.rows[0]["content"]+="unconfirmed"
    with pytest.raises(ValueError,match="different_baseline"):
        q.deliver(lambda k:(j,n),guard)
    assert len(n.rows)==2 and j.read(3,"intent") is None and key in q.pending


def test_immutable_receipts_confirm_every_historical_version_before_reuse():
    graph,_,group,view,pin,j,n=bundle()
    page=view.original.page
    start=aq.VerifiedHistory(n.kb,page,1,j.read)
    assert start.pin==pin and start.compare(page,n,guard) is None
    assert send(n,j,notes.project(*view.inputs,withdrawn={next(iter(view.uses))}).page)=="written"
    assert send(n,j,page)=="written"
    with pytest.raises(ValueError,match="changed_destination"):
        start.compare(page,n,guard)
    history=aq.VerifiedHistory(n.kb,page,3,j.read)
    assert history.compare(page,n,guard) is None
    history.read(3,"verified").clear()
    q=aq.AnnotatedQueue(graph.task,[(view,history.pin)],guard)
    assert q.deliver(lambda k:(history,n),guard)==((group,"complete"),)
    with pytest.raises(ValueError,match="read_only_history"):
        history.put(4,"intent",{})
    n.rows[1]["content"]+="changed"
    with pytest.raises(ValueError,match="altered_history"):
        history.compare(page,n,guard)
    assert len(n.rows)==3 and not j.read(4,"intent")


@pytest.mark.parametrize("failure",("lost","swapped","id","deps","body","kind","manual","concurrent"))
def test_read_only_history_rejects_different_plan_or_missing_receipt(failure):
    _,_,_,view,_,j,n=bundle()
    page=view.original.page
    def read(i,kind):
        value=j.read(i,kind)
        if failure=="lost" and kind=="verified":
            return None
        if failure=="swapped":
            return dict(value,version=True)
        if failure=="id" and kind=="intent":
            return dict(value,page="different")
        return value
    if failure=="deps":
        page["draft"]["dependencies"]=[]
    if failure=="body":
        page["draft"]["content"]+="modified"
    if failure=="manual":
        n.rows[-1]["last_edit_source"]="manual"
    if failure=="concurrent":
        original=n.read
        calls=[]
        def race():
            calls.append(True)
            row=original()
            return dict(row,content="later") if len(calls)>=4 else row
        n.read=race
    with pytest.raises(ValueError):
        state=aq.VerifiedHistory(n.kb,page,1,read)
        if failure=="kind":
            state.read(1,"other")
        state.compare(page,n,guard)
    assert len(n.rows)==1 and not j.read(2,"intent")

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def session(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books import shelf_session
    return shelf_session


@pytest.mark.parametrize("reading,heavy",[(True,False),(True,True),(False,True),(False,False)])
def test_preflight_chooses_full_reserve_for_library_only(session,monkeypatch,reading,heavy):
    import sys
    from contexts import preflight as p
    monkeypatch.setitem(sys.modules,"resource_cycle",SimpleNamespace(inactive=lambda:True))
    monkeypatch.setitem(sys.modules,"d2_voice_cycle",SimpleNamespace(resident=lambda watch:[]))
    monkeypatch.setattr(p.desk,"verify_directory",lambda folder:None)
    monkeypatch.setattr(p,"os",SimpleNamespace(umask=lambda mask:None))
    monkeypatch.setattr(p,"Probe",lambda:SimpleNamespace(writes=[(0,99)],start_writes=99,used=5700))
    gates=[]
    def sample(probe,pause,healthy,idle,*,heavy):
        gates.append((pause,healthy,heavy))
        return [7900]
    monkeypatch.setattr(p,"reserve",sample)
    p.main(heavy,reading=reading)
    assert gates==[(session.reading_pause if reading else session.scheduled_pause,p.continuity,heavy or reading)]


def test_admission_failure_precedes_inference_and_saves_no_fake_progress(session):
    calls=[]
    def block(n):
        calls.append(n)
        raise InterruptedError("continuity")
    parent=SimpleNamespace(monitor=lambda *a:pytest.fail("opened stream"))
    meter=session.BatchBudget(parent,lambda:1,admit=block)
    with pytest.raises(InterruptedError,match="continuity"):
        meter.monitor(None,1,lambda:None)
    assert meter.calls==0 and calls==[1]


@pytest.mark.parametrize("n",[1,2,4])
def test_every_cold_start_rechecks_room_after_reading_the_ledger(session,n):
    from contexts.preflight import before_stream
    seen=[]
    probe=SimpleNamespace(read=lambda:1,room=7900)
    def drift(_):
        seen.append(1)
        if len(seen)==8:
            probe.room=7679
    with pytest.raises(InterruptedError,match="headroom"):
        before_stream(n,lambda:None,lambda:None,lambda:True,lambda:True,
                      lambda _:[],"local",probe=probe,wait=drift)
    assert len(seen)==8


def test_cold_gate_rechecks_service_and_keeps_session_swap_budget(session):
    from contexts.preflight import before_stream
    probe=SimpleNamespace(read=lambda:1,room=7777)
    samples=[]
    def watch():
        if len(samples)>=5:
            raise InterruptedError("swap")
    args=(1,watch,lambda:None,lambda:True,lambda:True,lambda _:[],"local")
    with pytest.raises(InterruptedError,match="swap"):
        before_stream(*args,probe=probe,wait=samples.append)
    assert len(samples)==5
    models=iter([[],[],[],[{"digest":"other"}]])
    with pytest.raises(InterruptedError,match="in_use"):
        before_stream(1,lambda:None,*args[2:5],lambda _:next(models),"local",probe=probe,wait=lambda _:None)
    assert before_stream(1,lambda:None,*args[2:],probe=probe,wait=lambda _:None)==[7777]*8


@pytest.mark.parametrize("n,loaded",[(1,[{"digest":"local"}]),(2,[{"digest":"other"}]),
    (3,[{"digest":"local","remote_host":"cloud"}]),(2,[{"digest":"local"}]*2),(4,None)])
def test_only_our_own_local_model_can_continue(session,n,loaded):
    from contexts.preflight import before_stream
    with pytest.raises(InterruptedError):
        before_stream(n,lambda:None,lambda:None,lambda:True,lambda:True,lambda _:loaded,"local")


def test_warm_lease_rechecks_health_but_does_not_require_a_second_models_memory(session):
    from contexts.preflight import before_stream
    def check(healthy):
        return before_stream(2,lambda:None,lambda:None,healthy,lambda:True,
                             lambda _:[{"digest":"local"}],"local",wait=lambda _:pytest.fail("cold"))
    assert check(lambda:True)==[]
    with pytest.raises(InterruptedError,match="continuity"):
        check(lambda:False)


def test_exact_repair_coverage_and_no_new_first_pass(session):
    rp = session.reading_priority
    def part(ledger, *entries):
        return dict(entry=dict(ledger=ledger,bindings=list(entries)),
                    summary=dict(counts=dict(second=sum(b-a for _,a,b in entries))))
    old = part("A",["old",0,1])
    leaves = [["p",4,8,"split"],["p",2,3,"retry"]]
    new = part("A",["old",0,1],["p",2,3],["p",4,6])
    assert rp.recovered(old,new,leaves)==3
    with pytest.raises(ValueError,match="outside_recovery"):
        rp.recovered(old,part("A",["old",0,1],["p",2,4]),leaves)
    with pytest.raises(ValueError,match="changed_baseline"):
        rp.recovered(old,part("B",["old",0,1]),leaves)
    with pytest.raises(ValueError,match="changed_baseline"):
        rp.recovered(old,part("A",["p",2,3]),leaves)
    with pytest.raises(ValueError,match="overlapping_leaves"):
        rp.points(leaves+[["p",5,6,"split"]])


def test_repair_ignores_normal_requests_and_finished_siblings(session,monkeypatch):
    rp = session.reading_priority
    reader = SimpleNamespace(maximum=4,store={},check=lambda:None)
    oc = SimpleNamespace(request=lambda book,rows,a,b,model:(f"{a}-{b}",))
    def replay(*args):
        yield args[5],args[6],args[-1]
    monkeypatch.setattr(rp,"make",replay)
    def scheduled():
        return list(rp.restore(reader,oc,None,[],SimpleNamespace(handle="p"),0,8,None,{},
                               [["p",2,4,"split"]]))
    with pytest.raises(ValueError,match="invalid_tree"):
        scheduled()
    for h in ["0-8","0-4"]:
        reader.store[rp.key(["ordered-truncation",h])] = dict(request=h,issue="incomplete")
    assert scheduled()==[(0,2,0),(2,4,4),(4,8,0)]
    reader.store["0-4"] = {}
    with pytest.raises(ValueError,match="conflicting_truncation"):
        scheduled()


def test_restore_one_sentence_only_after_failure(session,monkeypatch):
    rp = session.reading_priority
    oc = SimpleNamespace(request=lambda *args:("handle",))
    reader = SimpleNamespace(maximum=4,store={},check=lambda:None)
    monkeypatch.setattr(rp,"make",lambda *args:[args[-1]])
    def attempt(reason):
        return list(rp.restore(reader,oc,None,[],SimpleNamespace(handle="p"),3,4,None,{},
                               [["p",3,4,reason]]))
    with pytest.raises(ValueError,match="not_interrupted"):
        attempt("retry")
    reader.store[rp.key(["ordered-truncation","handle"])] = dict(request="handle",issue="incomplete")
    assert attempt("retry")==[4]
    with pytest.raises(ValueError):
        attempt("manual")


def test_only_incomplete_retryable_groups_and_unique_editions(session):
    rp = session.reading_priority
    plan = dict(groups=[dict(book=n,root=2,need_second=1,stage="second") for n in [1,2,3]])
    leaves = [[n,2,"h",0,1,k] for n,k in enumerate(("split","retry","manual"),1)]
    audit = dict(interruptions=leaves,counts=dict(after_failure=3),by_edition={
        n:{"2":dict(after_failure=1,pending=1,blocked_single=int(n==3))} for n in (1,2,3)})
    assert [r["book"] for r in rp.recover_rows(plan,audit,{i:i for i in [1,2,3]})]==[2,1]
    audit["counts"]["after_failure"] = 4
    with pytest.raises(ValueError,match="lost_leaf"):
        rp.recover_rows(plan,audit,{i:i for i in [1,2,3]})


def test_pilot_preserves_unplaced_text_and_chapter_order(session):
    rp = session.reading_priority
    a,b = rp.PILOT[:2]
    def row(n,r,issues=None,second=0):
        return dict(book=n,root=r,kind="chapter",stage="second",lines=4,first=4,second=second,
                    issues=issues or [])
    rows = [row(a,0,["image_gap"]),row(a,2),row(a,3,second=1),row(b,0,["outside_chapter"])]
    assert rp.pilot_rows(dict(groups=rows))==[rows[2],rows[3]]
    assert rp.per_book(rows)==[rows[0],rows[3]]


def script(session, batches, progress, recovered=None, pause=None, step=1):
    seen = []
    rows = [{"book":n} for n in progress]
    def advance(row):
        n = row["book"]
        seen.append(n)
        progress[n] -= step
    def check():
        if pause and len(seen)==pause:
            raise InterruptedError
    reason = session.schedule(rows,batches,lambda r:r["book"]==recovered,advance,
                              check,lambda r:progress[r["book"]])
    return reason,seen


def test_serial_round_robin_stops_after_chapter(session):
    assert script(session,8,{1:2,2:1,3:3})==("advanced",[1,2,3,1,3,3])
    assert script(session,2,{1:4,2:4,3:4})==("advanced",[1,2])
    assert script(session,0,{3:3})==("verified",[])


def test_uncommitted_answers_in_later_edition_block_all_inference(session):
    assert script(session,6,{4:4,5:5,6:3},recovered=6)==("recovered",[])


def test_interruption_is_terminal_and_no_other_book_advances(session):
    progress = {5:2,6:8}
    with pytest.raises(InterruptedError):
        script(session,8,progress,pause=1)
    assert progress=={5:1,6:8}


def test_stall_does_not_burn_further_batches(session):
    assert script(session,8,{3:1,4:3},step=0)==("unchanged",[3])
    with pytest.raises(ValueError,match="regression"):
        script(session,1,{3:1},step=-1)


@pytest.mark.parametrize("batches",[-1,9,False,3.5])
def test_no_unbounded_call(session,batches):
    with pytest.raises(ValueError,match="session_limits"):
        script(session,batches,{3:1})


def test_recheck_pressure_for_every_call(session):
    pressure = [1,2]
    events = []
    parent = SimpleNamespace(before_request=lambda c:events.append(("before",c)),
                             after_receipt=lambda c:events.append(("after",c)))
    meter = session.BatchBudget(parent,lambda:pressure.pop(0))
    meter.before_request(0)
    meter.after_receipt(1)
    with pytest.raises(InterruptedError):
        meter.before_request(1)
    assert meter.calls==1 and events==[("before",0),("after",1),("before",1)]
    another = session.BatchBudget(parent,lambda:1)
    for i in range(4):
        another.before_request(i)
        another.after_receipt(i+1)
    with pytest.raises(ValueError,match="batch_size"):
        another.before_request(4)


def test_preserve_streaming_budget_and_stop_between_frames(session):
    from contextlib import nullcontext
    from d2_chapter_budget import ChapterBudget
    saved = []
    samples = iter(({"pressure":"normal","swap":0},{"pressure":"normal","swap":2**30}))
    parent = ChapterBudget(SimpleNamespace(event=lambda *a,**kw:saved.append((a,kw))),
                           lambda prev:next(samples))
    meter = session.BatchBudget(parent,lambda:1)
    meter.before_request(0)
    parent.next_sample = 0
    response = SimpleNamespace(iter_lines=lambda:iter(["first","second"]))
    client = SimpleNamespace(stream=lambda:nullcontext(response))
    with meter.monitor(client,1,lambda:None).stream() as stream:
        lines = stream.iter_lines()
        assert next(lines)=="first"
        with pytest.raises(InterruptedError):
            next(lines)
    assert parent.stopped and saved[-1][1]["stage"]=="stream"
    assert saved[-1][1]["reason"]=="swap_growth" and meter.calls==0


@pytest.mark.parametrize("rows,clock,expected,paused", [
    (["","", "never"], [0,25,100,101], [], True),
    (["part"," ","","never"], [0,70,95,160,161], ["part"], True),
    (["","part","","last"], [0,25,79,109,120], ["part","last"], False),
])
def test_empty_heartbeats_cannot_keep_a_lease_indefinitely(session,monkeypatch,rows,clock,expected,paused):
    from contextlib import nullcontext
    from d2_chapter_budget import ChapterBudget
    saved = []
    parent = ChapterBudget(SimpleNamespace(event=lambda *a,**kw:saved.append(kw)),
                           lambda _:{"pressure":"normal","swap":0})
    parent.next_sample = float("inf")
    meter = session.BatchBudget(parent,lambda:1)
    ticks = iter(clock)
    monkeypatch.setattr(session,"monotonic",lambda:next(ticks))
    client = SimpleNamespace(stream=lambda:nullcontext(SimpleNamespace(iter_lines=lambda:iter(rows))))
    received = []
    with meter.monitor(client,1,lambda:None).stream() as stream:
        with pytest.raises(InterruptedError,match="model_keepalive_only") if paused else nullcontext():
            received.extend(stream.iter_lines())
    assert received==expected and parent.stopped is paused and meter.calls==0
    assert [e["reason"] for e in saved]==(["model_keepalive_only"] if paused else [])


@pytest.mark.parametrize("mode,apps,reason",[
    ("auto",{"site":True,"wx":[True,True]},None),
    ("auto",{"site":False,"wx":[True,True]},"site_health_pending"),
    ("auto",{"site":True,"wx":[True,False]},"foreground_health_pending"),
    ("pause",{"site":True,"wx":[True,True]},"scheduler_paused"),
    ("focus",{"site":True,"wx":[True,True]},"scheduler_paused"),
    ("auto",{},"scheduler_unavailable"),
])
def test_generation_only_reads_schedule_and_never_copies_its_contents(session,monkeypatch,mode,apps,reason):
    import io, json, os, socket, time
    commands,events = [],[]
    payload = dict(time=int(time.time()),mode=mode,apps=apps,events=["unrelated_private_data"])
    class Status:
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def settimeout(self,t):assert t<=2
        def connect(self,p):pass
        def sendall(self,b):commands.append(b)
        def makefile(self,f):return io.BytesIO(json.dumps(payload).encode()+b"\n")
    monkeypatch.setattr(socket,"socket",lambda *a:Status())
    path=SimpleNamespace(is_symlink=lambda:False,is_socket=lambda:True,stat=lambda:SimpleNamespace(st_uid=os.getuid()))
    read=session.scheduled_pause
    monkeypatch.setattr(session,"scheduled_pause",lambda **options:read(path,**options))
    store=SimpleNamespace(event=lambda *a,**kw:events.append(kw))
    if reason:
        with pytest.raises(InterruptedError,match=reason):
            session.require_ready(store,"session")
        assert events==[dict(stage="before_model",reason=reason)]
    else:
        session.require_ready(store,"session")
        assert not events
    assert commands == [b'{"op":"status"}\n']
    payload["time"]-=300
    assert read(path)=="scheduler_unavailable"
    payload.update(time=int(time.time()),mode="library",protocol=21,until=int(time.time())+60,
                   target="",storageError=False,registryError=False,archiveUnknown=False)
    assert read(path)=="scheduler_paused"  # native service and blind-trial callers
    assert read(path,reading=True)==(reason if mode=="auto" else None)
    assert commands == [b'{"op":"status"}\n']*4


@pytest.mark.parametrize("bad",[
    dict(until=100), dict(until=100+721*60), dict(until=True), dict(protocol=20),
    dict(archiveUnknown=True),dict(registryError=True),dict(storageError=True),
    dict(target="other"),dict(mode="pause"),dict(mode="focus"),dict(mode="hermes"),dict(mode="target"),
])
def test_library_preference_is_bounded_and_never_bypasses_manual_stop(session,bad):
    state=dict(mode="library",time=100,until=160,protocol=21,target="",
               storageError=False,registryError=False,archiveUnknown=False)
    assert session.accepts_mode(state,True)
    assert not session.accepts_mode({**state,**bad},True)
    assert not session.accepts_mode(state,False)


def test_control_cannot_add_answers_or_move_any_live_head(session):
    from books.verify_session import Control
    journal = []
    store = SimpleNamespace(get=lambda k:None,event=lambda *a,**kw:journal.append(a))
    old = {"counts":{"lines":1},"state":"private_compilation"}
    shadow = Control(store,"unit.status",old)
    new = dict(old,counts={"lines":2})
    key = session.key(new)
    with pytest.raises(ValueError,match="non_deterministic"):
        shadow.put("f"*64,new)
    shadow.put(key,new)
    assert shadow.get(key)==new and store.get(key) is None
    head = dict(checkpoint=key,**new)
    with pytest.raises(ValueError,match="unexpected_append"):
        shadow.append(session.BASE,"different",head)
    shadow.append(session.BASE,"unit.status",head)
    assert shadow.last(session.BASE/"unit.status")==head
    shadow.event("book-compilation",key,"saved")
    shadow.event("chapter-budget","trial","sample")
    assert journal==[("chapter-budget","trial","sample")]


def baseline():
    def book(n):
        c = dict(lines=4,first=2,second=1,need_first=2,need_second=1,drafts=1)
        groups = [dict(root=1,id="x",counts=c),dict(root=2,id="y",counts={"lines":0})]
        return dict(edition=str(n),ordinal=n,queue="q",legacy="l",summary=dict(groups=groups,counts=c),
                    entry=dict(snapshot=str(n),ledger="ledger",bindings=[["a",0,1,"b","c","d"]]))
    before = dict(state="private_compilation",books={"1":"a","2":"b","3":"c"},
                  counts=dict(lines=12,first=6,second=3,need_first=6,need_second=3,drafts=3))
    store = dict(a=book(1),b=book(2),c=book(3),d=book(1),e=book(3),
                 ledger={"replies":{"a":"v"}},extended={"replies":{"a":"v","y":"z"}})
    for slot in ("d","e"):
        store[slot]["entry"]["ledger"]="extended"
        store[slot]["summary"]["counts"].update(first=3,need_first=1,need_second=2)
    return before,[{"book":1,"root":1},{"book":3,"root":1}],{1:"d",3:"e"},store


def test_merge_two_books_is_equivalent_to_two_serial_advances(session):
    before,rows,stage,store = baseline()
    saved = deepcopy(before)
    def combine(old,rows,stage):
        return session.combine(old,rows,stage,store.__getitem__,lambda:None)
    result = combine(before,rows,stage)
    assert result==combine(combine(before,rows[:1],{1:"d"}),rows[1:],{3:"e"})
    assert before==saved and result["books"]["2"]=="b"
    assert result["counts"]["first"]==8 and result["counts"]["second"]==3
    assert combine(result,rows,stage)==result


@pytest.mark.parametrize("issue",["wrong_edition","missing","revision","neighbour","old_answer","binding",
                                  "ordinal","stale_total","regression","root"])
def test_reject_changes_outside_bound_set(session,issue):
    before,rows,stage,store = baseline()
    d = store["d"]
    if issue=="wrong_edition":
        stage[1]="e"
    elif issue=="missing":
        stage.pop(3)
    elif issue=="revision":
        d["entry"]["snapshot"]="new"
    elif issue=="neighbour":
        d["summary"]["groups"][1]["id"]="new"
    elif issue=="old_answer":
        store["extended"]["replies"]["a"]="other"
    elif issue=="binding":
        d["entry"]["bindings"]=[]
    elif issue=="ordinal":
        store["b"]["ordinal"]=1
    elif issue=="stale_total":
        before["counts"]["lines"]+=1
    elif issue=="regression":
        d["summary"]["counts"].update(first=1,need_first=3,need_second=0)
    else:
        rows[0]["root"]=9
    with pytest.raises(ValueError):
        session.combine(before,rows,stage,store.__getitem__,lambda:None)

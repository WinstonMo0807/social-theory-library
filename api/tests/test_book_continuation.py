from pathlib import Path
import pytest


@pytest.fixture
def coordinate(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from books.continue_chapter import coordinate
    return coordinate


@pytest.mark.parametrize("orphan,expected,requested",[
    (False,"advanced",True),(True,"recovered",True),(False,"replayed",False)])
def test_projection_follows_only_the_selected_book_checkpoint(coordinate,orphan,expected,requested):
    state = dict(source="a",knowledge_source="a",remaining=12)
    steps = []
    def compile_step(n):
        steps.append(n)
        if n or orphan:
            state.update(source="b",remaining=9)
    def refresh():
        steps.append("refresh")
        state["knowledge_source"] = state["source"]
    status,now = coordinate("a",requested,state.copy,compile_step,refresh,lambda:True)
    assert status==expected and now["source"]==now["knowledge_source"]
    assert steps==([0,"refresh"] if orphan else [0,1,"refresh"] if requested else [0])


def test_stop_between_ledger_and_projection_repairs_without_new_generation(coordinate):
    state = dict(source="a",knowledge_source="a",remaining=12)
    work = []
    def compile_step(n):
        work.append(n)
        if n:
            state.update(source="b",remaining=8)
    def stop():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        coordinate("a",True,state.copy,compile_step,stop,lambda:True)
    assert work==[0,1] and state["source"]!=state["knowledge_source"]
    with pytest.raises(ValueError,match="stale_book"):
        coordinate("a",True,state.copy,compile_step,stop,lambda:True)
    with pytest.raises(ValueError,match="incomplete_refresh"):
        coordinate("b",True,state.copy,compile_step,lambda:None,lambda:True)
    result,_ = coordinate("b",True,state.copy,compile_step,
                          lambda:state.update(knowledge_source="b"),lambda:False)
    assert result=="repaired" and work==[0,1]


def test_no_false_advancement_and_no_busy_retry(coordinate):
    state = dict(source="a",knowledge_source="a",remaining=1)
    calls = []
    with pytest.raises(InterruptedError):
        coordinate("a",True,state.copy,calls.append,lambda:None,lambda:False)
    assert calls==[0]
    def changed():
        state["source"] = "b"
        return True
    with pytest.raises(ValueError,match="stale_book"):
        coordinate("a",True,state.copy,calls.append,lambda:None,changed)
    assert calls==[0,0]
    state.update(source="a")
    assert coordinate("a",True,state.copy,calls.append,lambda:None,lambda:True)[0]=="coverage_unchanged"
    assert calls==[0,0,0,1]
    state.update(remaining=0)
    assert coordinate("a",True,state.copy,calls.append,lambda:None,lambda:True)[0]=="awaiting_review"
    assert calls[-1]==0

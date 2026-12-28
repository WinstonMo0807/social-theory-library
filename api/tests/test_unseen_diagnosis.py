from pathlib import Path


def test_source_hit_needs_complete_visible_interval_in_exact_revision(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_unseen_score import contains, hits
    quote = dict(page_number=4,start=6,end=18)
    sentence = dict(page_number=4,start=1,end=48)
    evidence = dict(edition="ed",asset="pdf",rev="r",segments=[quote])
    target = dict(passage=evidence,line=dict(evidence,segments=[sentence]))
    short = dict(edition="ed",asset="pdf",revision="r",segments=[quote])
    full = dict(short,segments=[sentence])
    partial = dict(short,segments=[dict(quote,end=12),dict(quote,start=12)])
    assert not contains(partial,evidence) and contains(partial,evidence,same_page=True)
    for k in ("revision","edition","asset"):
        assert not contains(dict(full,**{k:"changed"}),evidence,same_page=True)
    refs = dict(a=full,b=short,c=partial)
    record = dict(refs=refs,ids=dict(s_sparse=["b"],s_dense=[],s_contextual=[],S_pool=[],
                  original=["c"],dense=[],native=["c"],patched=["b"],W_pool=["b"],D_pool=["a"]),
                  entered=["a"],arms=dict(A=[],B=["c"],C=["b"],D=["a"]))
    scores = hits(record,target)
    assert scores["A"]["raw"] and not scores["A"]["pool"]
    assert scores["B"]["page"] and not scores["B"]["top20"]
    assert scores["C"]["first"] and not scores["C"]["whole"]
    assert scores["D"]["first"] and scores["D"]["whole"]


def test_recall_diagnosis_distinguishes_prefix_and_no_match(monkeypatch):
    import pytest
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_prefix import classify
    prefix=list(range(100))
    assert classify(1,101,prefix,[101]) == "cut"
    assert classify(0,101,prefix,[101]) == "no_match"
    assert classify(1,101,prefix,[97]) == "returned"
    with pytest.raises(ValueError):
        classify(1,100,prefix,[101])
    with pytest.raises(ValueError):
        classify(0,101,prefix,[97])
    with pytest.raises(ValueError):
        classify(1,101,prefix[1:],[101])


def test_only_keyword_list_changes_and_never_reuses_patched_fusion(monkeypatch):
    import pytest
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_focus import replace_branch
    def input_row():
        return dict(ids=dict(original=["x","y"],patched=["y","x"],dense=["v"],
                            native=["v","x"],candidate=["v","y"]),us={})
    new=dict(original=["x","y"],patched=["y","x"],focused=["z","y"],focused_us=50)
    out=replace_branch(input_row(),new)
    assert out==dict(ids=dict(original=["x","y"],previous=["y","x"],dense=["v"],
                             patched=["z","y"],native=["v","x"]),us=dict(focused=50))
    for k in ("original","patched"):
        with pytest.raises(ValueError):
            replace_branch(input_row(),dict(new,**{k:new[k][::-1]}))


def test_nested_keyword_reader_holds_one_writer_and_releases_on_failure(monkeypatch,tmp_path):
    import pytest
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import d2_focus_replay as replay
    monkeypatch.setattr(replay,"BASE",tmp_path)
    log=[]

    class Writer:
        def __init__(self,path):
            self.root=path

        def __enter__(self):
            log.append("lock")
            return self

        def __exit__(self,*args):
            log.append("unlock")

        def get(self,key):
            return key

        def put(self):
            raise AssertionError

    archive=replay.shared_archive(Writer)
    path=tmp_path/"artifacts"
    with pytest.raises(InterruptedError):
        with archive(path) as writer:
            assert hasattr(writer,"put")
            with archive(path) as reader:
                assert reader.get("a")=="a" and not hasattr(reader,"put")
                with pytest.raises(ValueError):
                    with archive(tmp_path/"other"):
                        raise AssertionError
                raise InterruptedError
    with archive(path) as resumed:
        assert hasattr(resumed,"put")
    assert log==["lock","unlock","lock","unlock"]


def test_paired_desk_rejects_withdrawal_even_outside_displayed_candidate(monkeypatch,tmp_path):
    import pytest
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import blind_review as br
    base=tmp_path/"queue"
    base.mkdir(mode=0o700)
    monkeypatch.setattr(br,"BASE",base)
    active={str(i):"v" for i in range(58)}
    prompts={str(i):"题"+str(i) for i in range(24)}
    packet=dict(scope=dict(active),prompts=prompts,items=[
        dict(question=q,candidates=[dict(id=q,edition="0",source_revision="v")]) for q in prompts])
    monkeypatch.setattr(br,"read",lambda f,h:packet)
    monkeypatch.setattr(br,"edition_scope_records",lambda _: [(k,v,None) for k,v in active.items()])
    stamp,queue,scope=br.select_queue("theory",["public"])
    assert stamp==br.PAIRED and stamp!=br.MASKED and len(queue)==24 and len(scope)==58
    with pytest.raises(ValueError):
        br.select_queue("unknown",["public"])
    active["57"]="rev2"
    with pytest.raises(ValueError):
        br.select_queue("theory",["public"])
    del active["57"]
    with pytest.raises(ValueError):
        br.current_scope(scope,["public"])


def test_online_focus_is_separate_and_restores_program_on_failure(monkeypatch,tmp_path):
    import os
    import sys
    import pytest
    from contextlib import nullcontext
    from hashlib import sha256
    from types import SimpleNamespace
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import d2_console as app
    server=tmp_path/"program"
    candidate=tmp_path/"candidate"
    server.write_bytes(b"current")
    candidate.write_bytes(b"new")
    binary=lambda p: sha256(p.read_bytes()).hexdigest()
    original=binary(server)
    monkeypatch.setattr(app,"LIVE",tmp_path)
    (tmp_path/"confinement.json").write_text("{}")
    monkeypatch.setattr(app,"FOCUS_BUILD",candidate)
    monkeypatch.setattr(app,"FOCUS_SHA",binary(candidate))
    monkeypatch.setitem(sys.modules,"deploy",SimpleNamespace(binary=binary,server=server,new=original,
                     inactive=lambda: True,config=lambda:{}))
    monkeypatch.setitem(sys.modules,"resource_cycle",SimpleNamespace(wk=SimpleNamespace(
                      exclusive_operation=lambda:nullcontext(None))))
    def fail(folder,*args):
        os.link(server,folder/"WeKnora.before")
        os.link(candidate,folder/"trial")
        os.replace(folder/"trial",server)
        raise InterruptedError
    monkeypatch.setattr(app,"_trial",fail)
    with pytest.raises(RuntimeError,match="focus_only"):
        app.trial(tmp_path,lambda:None,wiki_probe=True,focus_probe=True)
    with pytest.raises(InterruptedError):
        app.trial(tmp_path,lambda:None,focus_probe=True)
    assert binary(server)==original and server.samefile(tmp_path/"WeKnora.before")
    assert candidate.read_bytes()==b"new"

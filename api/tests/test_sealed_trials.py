"""Regression tests for archival checks without using any reader data or model."""
from hashlib import sha256
import json
from pathlib import Path

import pytest


@pytest.fixture
def history(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from maintenance import sealed_trials
    return sealed_trials


def store(path, payload):
    raw = json.dumps(payload).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def test_separate_programs_have_separate_nested_digests(history):
    files = {history.EVAL+"scholar/"+n+".py":n for n in (*history.PAIRED,
             "paired_review","exit_coverage","theory_replication")}
    for name in ["contexts/session.py","contexts/batch_guard.py"]:
        files[history.EVAL+name] = name
    for name in ["result_readings","reading_candidates"]:
        files[history.CORE+"research/"+name+".py"] = name
    def code(n):
        return history.program(n,dict(protocol=dict(version=f"scholar-{n}")),"first",files)
    old = [code(n) for n in range(1,5)]
    assert old[0]=="first" and len(set(old))==4
    files[history.EVAL+"contexts/batch_guard.py"] = "changed"
    assert old[:3]==[code(n) for n in range(1,4)] and old[3]!=code(4)
    with pytest.raises(ValueError):
        history.program(3,dict(protocol=dict(version="scholar-4")),"first",files)


@pytest.mark.parametrize("bad", ["none","changed","short","swapped","seal","question","code",
                                 "reply","identity","path","pause","binding","plan"])
def test_only_the_registered_batch_can_verify(history,tmp_path,bad):
    ids = [str(n) for n in range(24)]
    questions = store(tmp_path/"queries.json",dict.fromkeys(ids,"synthetic"))
    plan = dict(code="old",batches=[questions,"unused"])
    seal = dict(plan="plan", code="old",binding="binding",identity="identity",
                questions=questions,number=1)
    if bad in ("identity","code","binding","plan"):
        seal[bad] = "other"
    stamp = store(tmp_path/"seal.json",seal)
    records = {}
    entries = {}
    for i,q in enumerate(ids):
        handle = history.key(i)
        item = dict(query=q,seal=stamp)
        if i==0:
            if bad=="path":
                handle = "../not-a-handle"
            if bad=="swapped":
                item["query"] = ids[-1]
            if bad=="seal":
                item["seal"] = "different"
        sig = history.key(item)
        entries[q] = [handle,sig]
        records[handle] = dict(key=handle,digest=sig,body=item)
        if i==0 and bad=="reply":
            item["after"] = True
    if bad=="short":
        entries.pop(ids[-1])
    result = store(tmp_path/"results.json",dict(seal=stamp,entries=entries))
    if bad=="changed":
        store(tmp_path/"results.json",{})
    if bad=="question":
        store(tmp_path/"queries.json",dict.fromkeys(ids,"modified"))
    calls = []
    def fetch(handle):
        calls.append(handle)
        return records[handle]
    def check():
        if bad=="pause":
            raise InterruptedError()
    def run():
        return history.verify_shard(tmp_path,plan,"plan",("binding",dict(identity="identity")),
                                    result,1,fetch,check)
    if bad=="none":
        assert run()==set(ids) and len(calls)==24
    else:
        with pytest.raises(InterruptedError if bad=="pause" else ValueError):
            run()
        if bad in ("path","pause","code","changed","question"):
            assert not calls


def test_read_only_audit_never_uses_the_current_module_as_a_replacement(history,tmp_path):
    assert history.projected("api/catalog/services/retrieval/old.py")
    assert not history.projected("api/catalog/services/retrieval/new/module.py")
    assert not history.projected("evals/weknora/maintenance/sealed_trials.py")
    source = tmp_path/"before.json"
    stamp = store(source,{"a":1})
    (tmp_path/"link").symlink_to(source)
    with pytest.raises(ValueError):
        history.record(tmp_path/"link", stamp)
    with pytest.raises(ValueError):
        history.record(tmp_path/"missing", stamp)

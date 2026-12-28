"""Append from two mature Wiki histories without touching a real service or original journal."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.research import annotated_queue as aq, worksheet_continuation as wc
from .test_annotated_queue import bundle, drain, guard, send, Journal, Native


@pytest.fixture
def adapter(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    from maintenance import worksheet_continuation
    return worksheet_continuation


def scenario(count):
    graph, state, group, view, _, _, _ = bundle()
    old, remote = Journal(), Native()
    first, second = view.original.scope
    held = aq.evidence.project(*view.inputs, withdrawn={first}).page
    for i in range(count):
        page = view.original.page if (count-i) % 2 else held
        assert send(remote, old, page) == "written"
    prefix = aq.VerifiedHistory(remote.kb, view.original.page, count, old.read)

    def open_queue(label, holds):
        state[:] = ["trial-" + label, holds]
        graph.task.sync()
        drain(graph)
        return aq.AnnotatedQueue(graph.task, [(view,prefix.pin)], guard)
    return open_queue, group, old, remote, prefix, first, second


@pytest.mark.parametrize("count", [6, 11])
@pytest.mark.parametrize("lost", [False, True])
def test_put_only_on_existing_machine_page_and_recover(tmp_path, adapter, monkeypatch, count, lost):
    import d2_adopted_draft as upstream
    opening, group, old, remote, prefix, one, two = scenario(count)
    saved = deepcopy(old.entries)
    earlier = deepcopy(remote.rows)
    attempts = []

    def install(self, client, slug):
        self.kb, self.c, self.slug, self.calls = remote.kb, client, slug, 0
        self.page = "pages/" + slug

    def put(path, *, headers, json):
        prior = remote.read()
        assert path == "pages/" + prior["slug"] and json["version"] == prior["version"]
        assert json["status"] == "draft" and set(json) == {"status","content","version"}
        attempts.append(prior["version"])
        spec = {k:v for k,v in prior.items() if k not in (
            "content","id","version","knowledge_base_id","last_edit_source","last_editor_id")}
        row = remote.apply(spec, json["content"], json["version"])
        return SimpleNamespace(status_code=200, json=lambda:row)

    monkeypatch.setattr(upstream.Native, "__init__", install)
    monkeypatch.setattr(upstream.Native, "private", lambda self:None)
    monkeypatch.setattr(upstream.Native, "read", lambda self:remote.read())
    monkeypatch.setattr(upstream.Native, "history", lambda self,n:remote.history(n))
    client = SimpleNamespace(session=SimpleNamespace(put=put))
    monkeypatch.setattr(adapter, "BASE", tmp_path)
    route = dict(slug=remote.read()["slug"], kb=remote.kb)
    home = wc.location(tmp_path, route["slug"])
    assert wc.historical_route(tmp_path, route) == route

    def run(label, holds):
        queue = opening(label, holds)
        def connect(k):
            return adapter.destination(queue, k, prefix, client, guard)
        return queue.deliver(connect, guard)

    assert run("unchanged", set()) == ((group, "complete"),) and not home.exists()
    remote.interrupt = lost
    if lost:
        with pytest.raises(TimeoutError):
            run("withheld", {one})
        assert adapter.Tail(home).keys() == {(count+1, "intent")}
        remote.interrupt = False
    # After an uncertain write the desired state may already have changed.
    assert run("overlap", {one,two}) == ((group,"written"),)
    with pytest.raises(ValueError, match="pending_wiki_audit"):
        wc.historical_route(tmp_path, route)
    checked = wc.historical_route(tmp_path, dict(route, matched=True, live=False, versions=count))
    assert not checked["matched"] and checked["versions"] == count and not checked["kb"] and not checked["slug"]
    assert run("same", {one,two}) == ((group,"complete"),)
    assert "https://" not in remote.read()["content"]
    assert run("one", {two}) == ((group,"written"),)
    assert run("clear", set()) == ((group,"written"),)
    assert run("restart", set()) == ((group,"complete"),)
    assert attempts == list(range(count, count+3+int(lost)))
    assert len(adapter.Tail(home).keys()) == 2 * len(attempts)
    assert remote.read()["content"] == earlier[-1]["content"]
    assert remote.rows[:count] == earlier and old.entries == saved
    assert all(b"https://" not in f.read_bytes() for f in home.iterdir())


@pytest.mark.parametrize("fault", ["old","gap","ack","owner","plan","changed","manual","file"])
def test_refuse_without_rewriting_a_prefix(tmp_path, adapter, fault):
    opening, group, old, native, history, a, b = scenario(6)
    root = tmp_path/"append"
    root.mkdir(mode=0o700)
    tail = adapter.Tail(root)
    queue = opening("a", {a})
    log = wc.Continuation(queue, group, history, tail)
    item = log.proposal()
    if fault == "file":
        (root/"unknown").touch()
    if fault == "gap":
        tail.put(8, "intent", dict(item, version=8))
    if fault == "ack":
        tail.put(7, "verified", item)
    if fault == "owner":
        tail.put(7, "intent", dict(item, page="another"))
    if fault == "changed":
        log.put(7, "intent", item)
        queue = opening("b", {b})
    if fault == "manual":
        native.rows[3]["last_edit_source"] = "user"
        native.rows[3]["content"] += "edited"
    before = deepcopy(native.rows)
    with pytest.raises(ValueError):
        if fault == "old":
            log.put(6, "verified", history.read(6,"verified"))
        elif fault == "plan":
            log.put(7, "intent", dict(item, projection="other"))
        else:
            queue.deliver(lambda _: (wc.Continuation(queue,group,history,tail), native), guard)
    assert native.rows == before and len(old.entries) == 12

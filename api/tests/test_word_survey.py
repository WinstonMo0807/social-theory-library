import random
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from catalog.services.retrieval import word_survey as survey
from .test_academic_reading import volume, guard


@pytest.mark.parametrize("mode", ["exact", "ignore_space"])
def test_positions_against_single_term_reader(mode):
    rng = random.Random(608)
    words = ["a", "aa", "aaa", "aaab", "bβ", "βa", "🌿", "🌿a β", "βbaaa", "aab", "甲", "社會行動"]
    for _ in range(45):
        v = volume("a", "aa", "a", "b", "\t", "β", "🌿", "a β", "社會", "行", "動",
                   *("".join(rng.choices("aab β\t🌿",k=rng.randrange(10))) for _ in range(24)))
        rows = list(survey.locate(v, words, mode, guard))
        assert rows == sorted(rows, key=lambda r:(r[3],r[4],r[1],r[2],r[0]))
        for i, word in enumerate(words):
            refs = [survey.proof(v, words, mode, pos) for pos in rows if pos[0]==i]
            assert refs == list(v.literal(word, guard, spacing=mode))


@pytest.mark.parametrize("words", [[], ["a"]*13, ["   "], ["a"*4097], ["ab", "a b"], ["\0"], [1]])
def test_bad_forms(words):
    with pytest.raises(ValueError):
        survey.needles(words, "ignore_space")


def test_blank_and_span_limit():
    assert not list(survey.locate(volume("甲","  ","乙"), ["甲乙"], "ignore_space", guard))
    with pytest.raises(ValueError,match="span_limit"):
        list(survey.locate(volume(*["a"]*101), ["a"*101], "exact", guard))


@pytest.fixture
def app(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import survey_desk as s
    tmp_path.chmod(0o700)
    monkeypatch.setattr(s, "ROOT", tmp_path/"local")
    monkeypatch.setattr(s, "BASE", tmp_path)
    monkeypatch.setattr(s, "_previous", None)
    return s


@pytest.fixture
def desk(app,monkeypatch):
    ids = [str(UUID(int=i)) for i in (1,2)]
    state = SimpleNamespace(actor="a", ids=ids, revision="r1", permitted=True, loaded=[])
    def authorize(_):
        if not state.permitted:
            raise PermissionError
        return state.actor
    def scope(actor, selected):
        assert set(selected) <= set(ids)
        return actor, ["permitted"], [dict(edition=i,rev=state.revision) for i in sorted(selected)]
    def load(item, statuses, check, raw_only):
        assert raw_only and statuses == ["permitted"]
        ed = item["edition"]
        state.loaded.append(ed)
        book = volume("甲"*11, "乙原", "文", " ", rev=state.revision) if ed == ids[0] else volume("异义")
        book.source["edition"] = ed
        return book
    monkeypatch.setattr(app,"access",authorize)
    monkeypatch.setattr(app,"current_operator",authorize)
    monkeypatch.setattr(app,"live_scope",scope)
    monkeypatch.setattr(app,"authorized_volume",load)
    def call(mode, monitor=lambda *a:None, **kwargs):
        data = dict(mode=mode, terms=["甲甲", "原文","异义字"], editions=ids, question="原始问题", spacing="exact")
        data.update(kwargs)
        return app.serve(state, dict(op="researchDesk",survey=data), monitor=monitor)
    return state,call


def test_bounded_scope_resume_variants_and_private_cache(desk,app):
    state,call = desk
    a,b = state.ids
    seal = call("status")["seal"]
    done = call("step", seal=seal)["done"]
    assert state.loaded == [a] and done == call("status", editions=[b,a])["done"]
    assert done[0]["variants"] == [10,1,0] and done[0]["blank"] == done[0]["crossing"] == 1
    with pytest.raises(ValueError):
        call("read",seal=seal,edition=b,cursor=0)
    assert call("step", seal=seal)["done"][1]["total"] == 0
    assert len(call("step", seal=seal)["done"]) == 2 and state.loaded == [a,b]
    result = call("read",seal=seal,edition=a,cursor=8)
    parts = result["hits"][-1]["parts"]
    assert len(result["hits"]) == 3 and [r["target"]["page"] for r in parts] == [2,3]
    assert "".join(p["exact"] for p in parts) == "原文"
    db = app.ROOT/(seal+".sqlite3")
    assert db.stat().st_mode & 0o077 == 0
    assert all(t.encode() not in db.read_bytes() for t in ["原始问题", "甲甲", "乙原"])
    other = call("status", editions=[b])["seal"]
    assert other != seal
    call("step", editions=[b], seal=other)
    assert state.loaded == [a,b,a,b]


def test_review_version_and_no_fabrication(app,desk):
    state,call = desk
    seal = call("status")["seal"]
    call("step", seal=seal)
    args = dict(seal=seal,edition=state.ids[0],cursor=0)
    hit = call("read",**args)["hits"][0]
    vote = dict(id=hit["id"],version=0,grade="indirect",reason="context")
    for invalid in [dict(vote,id="elsewhere"),dict(vote,version=True),dict(vote,reason="scope")]:
        with pytest.raises(ValueError):
            call("save",decision=invalid,**args)
    assert call("status")["done"][0]["reviewed"] == 0
    assert call("save",decision=vote,**args)["done"][0]["grades"] == {"indirect":1}
    with pytest.raises(ValueError):
        call("save",decision=vote,**args)
    changed = call("save", decision=dict(vote,version=1,grade="open",reason="scope"), **args)
    assert changed["done"][0]["grades"] == {"open":1} and changed["hits"][0]["version"] == 2
    db = sqlite3.connect(app.ROOT/(seal+".sqlite3"))
    assert db.execute("SELECT count(*) FROM reviews").fetchone() == (2,)
    db.close()
    state.actor = "b"
    assert call("status")["done"] == []


def test_changed_inputs_never_reuse_or_widen(desk):
    state,call = desk
    seal = call("status")["seal"]
    for data in [dict(question="新问题"),dict(terms=["甲"]),dict(spacing="ignore_space"),
                 dict(editions=[state.ids[1]]),dict(editions=[]),dict(path="/tmp"),dict(decision={})]:
        with pytest.raises(ValueError):
            call("step",seal=seal,**data)
    state.revision = "r2"
    with pytest.raises(ValueError,match="scope_changed"):
        call("step",seal=seal)
    state.permitted = False
    with pytest.raises(PermissionError):
        call("status")
    assert not state.loaded


@pytest.mark.parametrize("pause", ["hold", "withdraw", "revision"])
def test_rollback_on_last_check(pause,desk):
    state,call = desk
    seal = call("status")["seal"]
    def observe(force=False):
        if state.loaded and force:
            if pause == "hold":
                raise InterruptedError
            if pause == "withdraw":
                state.permitted = False
            else:
                state.revision = "new"
    with pytest.raises((ValueError,PermissionError,InterruptedError)):
        call("step",monitor=observe,seal=seal)
    state.permitted,state.revision = True,"r1"
    assert call("status")["done"] == []
    assert len(call("step",seal=seal)["done"]) == 1


def test_lost_hit_cannot_report_completed(desk,app):
    _,call = desk
    seal = call("status")["seal"]
    call("step",seal=seal)
    # Simulate an incomplete cache in a synthetic test-only directory.
    db = sqlite3.connect(app.ROOT/(seal+".sqlite3"))
    db.execute("UPDATE completed SET total=total+1,variants='[11,1,0]'")
    db.commit()
    db.close()
    with pytest.raises(ValueError, match="wrong_counts"):
        call("status")
    assert "暂停" in app.failure(ValueError("swap"))
    assert "private" not in app.failure(ValueError("/private/filename"))


def test_symlink_is_not_followed(desk,app,tmp_path):
    _,call = desk
    dest = tmp_path/"elsewhere"
    dest.mkdir(mode=0o700)
    app.ROOT.symlink_to(dest)
    with pytest.raises(ValueError):
        call("status")
    assert not list(dest.iterdir())


def test_survey_bridge_current_visibility(db,app,admin_user,reader_user,monkeypatch):
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import digest
    from tests.test_discovery_sessions_v308 import fixture_source
    import research_desk
    monkeypatch.setattr(app,"Monitor",lambda:lambda *args:None)
    ed,asset,_,docs = fixture_source(2)
    revision = docs[0].document_revision
    for index,raw in enumerate(["说明。社会", "行 动的前提。"],1):
        RevisionPage.objects.create(document_revision=revision,page_number=index,text=raw,content_hash=digest(raw))
    def request(mode, user=admin_user, **kw):
        data = dict(mode=mode,editions=[str(ed.pk)],question="概念条件",terms=["社会行动","前提"],spacing="ignore_space")
        data.update(kw)
        return research_desk.serve(user,dict(op="researchDesk",survey=data))
    with pytest.raises(PermissionError):
        request("status",reader_user)
    seal = request("status")["seal"]
    assert request("step",seal=seal)["done"][0]["crossing"] == 1
    args = dict(seal=seal,edition=str(ed.pk),cursor=0)
    view = request("read",**args)
    hit = view["hits"][0]
    assert [p["exact"] for p in hit["parts"]] == ["社会", "行 动"]
    assert [p["target"] for p in hit["parts"]] == [
        dict(asset=str(asset.pk),revision=str(revision.pk),page=i) for i in (1,2)]
    asset.access_status = "private"
    asset.save(update_fields=["access_status"])
    with pytest.raises(ValueError):
        request("read",**args)
    with pytest.raises(ValueError):
        request("save",**args,decision=dict(id=hit["id"],version=0,grade="open",reason="source"))


def test_memory_and_shared_budget(desk,app,monkeypatch):
    state,call = desk
    state.pk=state.actor
    live = dict(room=5000*2**20, stock=9000*2**20, written=11*2**30)
    host = SimpleNamespace(sysctl=lambda _: "1")
    monkeypatch.setitem(sys.modules,"operations_host",host)
    monkeypatch.setattr(app,"metrics",lambda h:live)
    seal = call("status",monitor=None)["seal"]
    call("step",monitor=None,seal=seal)
    live["written"] += 64*2**20
    with pytest.raises(ValueError,match="swap"):
        call("step",monitor=None,seal=seal)
    live["room"] = 4095*2**20
    with pytest.raises(ValueError,match="headroom"):
        call("step",monitor=None,seal=seal)
    host.sysctl = lambda _: "2"
    with pytest.raises(ValueError,match="held"):
        call("status",monitor=None)
    assert len(call("status")["done"]) == 1

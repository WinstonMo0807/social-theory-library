import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest

from catalog.services.retrieval import wiki_passages as pages


def uid(number):
    return str(UUID(int=number))


def materials():
    return {str(i):dict(form="作用",evidence=dict(work="w",edition="e",asset=uid(3),revision=uid(4),
            anchor=uid(i),checksum="sha",page=i*24,start=12,end=26,sentence=f"line{i}",
            cue=f"cue{i}",term=f"term{i}",mention=f"name{i}",block=str(i),target_kind="concept",
            target="obj",role=role)) for i,role in enumerate(("definition","condition"),1)}


@pytest.mark.parametrize("field", ["sentence","cue","term","anchor","block","mention"])
def test_source_withdrawal_preserves_independent_block(field):
    blocks = materials()
    before = pages.draft(blocks,["1","2"])
    evidence = blocks["1"]["evidence"]
    after = pages.draft(blocks,["1","2"],withdrawn=[evidence[field]])
    assert after == pages.draft({"2":blocks["2"]},["1","2"])
    assert uid(1) not in after["content"] and uid(2) in after["content"]
    assert after["revision"] != before["revision"]
    assert not after["retrieval_eligible"] and not after["publication_eligible"]
    assert pages.draft(blocks,["1","2"]) == before


def test_empty_draft_distinct_meaning_and_unsafe_term():
    blocks = materials()
    empty = pages.draft(blocks,["1","2"],withdrawn=[uid(4)])
    assert not empty["dependencies"] and "https://" not in empty["content"]
    blocks["2"]["evidence"]["target"] = "other"
    with pytest.raises(ValueError,match="different_subject"):
        pages.draft(blocks,["1","2"])
    blocks["1"]["form"] = "[[另一页]]"
    with pytest.raises(ValueError,match="invalid_block"):
        pages.draft(blocks,["1"])


def test_projection_rejects_replaced_file_and_partial_sentence():
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval.argument_reading import ArgumentIndex
    from tests.test_academic_reading import guard, volume
    from tests.test_argument_reading import guide
    book = volume("所谓群体有若干含义。")
    book.source.update(access="public",scope="s",asset_hash="file",text_hash="whole")
    lookup = ArgumentIndex(book,*guide(book),guard)
    text = book.pages[0].text
    segment = dict(page_number=1,start=0,end=len(text))
    src = SimpleNamespace(access="public",scope="s",work="w",edition="e",asset="a",revision="rev",
                          file_sha256="file",revision_checksum="whole",text_hash=digest(text),
                          segments=[segment],length=len(text),anchor=uid(1),anchor_hash="proof")
    def create():
        return pages.public_blocks(lookup,{"k":(src,text)},guard)
    assert len(create()) == 1
    for field in ("access","scope","edition","asset","revision","file_sha256","revision_checksum","text_hash"):
        old = getattr(src,field)
        setattr(src,field,"changed")
        with pytest.raises(ValueError):
            create()
        setattr(src,field,old)
    segment["end"] = 4
    text = text[:4]
    src.text_hash = digest(text)
    src.length = len(text)
    assert not create()


@pytest.fixture
def upstream(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import d2_wiki_revision as trial
    return trial


def test_draft_resume_history_and_edit_conflict(upstream,tmp_path):
    blocks = materials()
    plan = upstream.stages(blocks,upstream.comparison(blocks))
    state = dict(versions=[],shared=False,stop=True)
    kb = uid(6)
    info = dict(name="STL · 考证草稿（隔离）",type="document",id=kb,
                indexing_strategy=dict(graph_enabled=False,wiki_enabled=True,
                                       keyword_enabled=False,vector_enabled=False))
    def handle(req):
        path = req.url.path
        rows = state["versions"]
        if req.method == "GET":
            if path.endswith("/"+kb):
                return httpx.Response(200,json=dict(data=info))
            if path.endswith("/shares"):
                return httpx.Response(200,json=dict(data=dict(total=int(state["shared"]))))
            if "/revisions/" in path:
                v = int(req.url.params["version"])
                assert v < len(rows)
                return httpx.Response(200,json=dict(rows[v-1],page_id=uid(7),editor_id="actor",edit_source="pipeline"))
            assert "/pages/stl-d2-auto-" in path
            if not rows:
                return httpx.Response(404)
            return httpx.Response(200,json=rows[-1])
        body = json.loads(req.content)
        assert req.headers["X-STL-Wiki-Projection"] == "passage-v1"
        assert body["status"] == "draft"
        if req.method == "POST":
            assert not rows and path.endswith("/wiki/pages")
            rows.append(dict(body,id=uid(7),version=1,knowledge_base_id=kb,
                             last_edit_source="pipeline",last_editor_id="actor"))
            return httpx.Response(201,json=rows[-1])
        assert req.method == "PUT" and body["version"] == len(rows)
        rows.append(dict(rows[-1],content=body["content"],version=len(rows)+1))
        if state["stop"]:
            raise InterruptedError
        return httpx.Response(200,json=rows[-1])
    def run(folder):
        folder.mkdir()
        with httpx.Client(base_url=upstream.ORIGIN,transport=httpx.MockTransport(handle)) as session:
            client = SimpleNamespace(session=session,kb=uid(9))
            upstream.exercise(client,kb,plan,folder,lambda *_a,**_kw:None,lambda _:None)
    with pytest.raises(InterruptedError):
        run(tmp_path/"partial")
    assert len(state["versions"]) == 2
    state.update(shared=True,stop=False)
    with pytest.raises(ValueError,match="not_private"):
        run(tmp_path/"shared")
    assert len(state["versions"]) == 2
    state["shared"] = False
    run(tmp_path/"resume")
    run(tmp_path/"repeat")
    assert len(state["versions"]) == 3
    assert (tmp_path/"repeat/wiki-versions.json").read_bytes() == (tmp_path/"resume/wiki-versions.json").read_bytes()
    state["versions"][-1]["last_edit_source"] = "user"
    with pytest.raises(ValueError,match="incorrect_attribution"):
        run(tmp_path/"human")
    state["versions"][-1]["last_edit_source"] = "pipeline"
    state["versions"][-1]["content"] = "有人编辑过"
    with pytest.raises(ValueError,match="foreign_or_modified"):
        run(tmp_path/"edited")
    assert len(state["versions"]) == 3

"""No network, local business DB, reader data or inference in these tests."""
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def live(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from maintenance import live_editions
    return live_editions


class Store(dict):
    def put(self, stamp, row):
        assert stamp not in self
        self[stamp] = row


def row(**change):
    return dict(dict(group="pair",raw=2,returned=2,calls=1,models=0,
                initial_hit=True,final_hit=True,ms=8.,http_ms=5.),**change)


def test_case_resume_does_not_repeat_or_cross_scope(live):
    store=Store()
    calls=[]
    def run(scope="abc", program="run"):
        return live.case(store,program,2,scope,"pair",lambda:calls.append(1) or row(),lambda:None)
    initial=run()
    assert run()==initial and len(calls)==1
    assert run("changed")!=initial and run(program="revised")!=initial
    assert len(calls)==3
    initial["group"]="anonymous"
    with pytest.raises(ValueError,match="incomplete_case"):
        run()
    assert len(calls)==3


def test_held_during_verification_does_not_mark_success(live):
    store=Store()
    started=[]
    def guard():
        if started:
            raise InterruptedError()
    with pytest.raises(InterruptedError):
        live.case(store,"run",1,"a","pair",lambda:started.append(True) or row(),guard)
    assert store=={}


@pytest.mark.parametrize("change",[
    dict(returned=1),dict(returned=0),dict(raw=0),dict(models=1),dict(calls=2),
    dict(group="editions"),dict(returned=True),dict(final_hit=False),dict(final_hit=1),
    dict(raw=0,returned=0),dict(ms=float("nan")),dict(http_ms=-1),dict(ms=4.),
    dict(text="never log a question"),dict(raw=21,returned=21)])
def test_reject_partial_or_sensitive_case(live,change):
    store=Store()
    with pytest.raises(ValueError,match="incomplete_case"):
        live.case(store,"run",1,"a","pair",lambda:row(**change),lambda:None)
    assert not store


def test_empty_result_recorded_as_miss(live):
    item=row(raw=0,returned=0,initial_hit=False,final_hit=False)
    store=Store()
    result=live.case(store,"run",3,"a","pair",lambda:item,lambda:None)
    assert result["raw"]==0 and result["final_hit"] is False


def remote(live,requested,observed,hits=None):
    books={"a":{"kb":"kb-a"},"b":{"kb":"kb-b"},"other":{"kb":"kb-c"}}
    documents={"a":"d1","b":"d2","other":"d3"}
    def request(path,json):
        requested.append(True)
        res=SimpleNamespace()
        res.raise_for_status=lambda:res
        res.json=lambda:dict(success=True,data=hits)
        return res
    return live.instrument(request,books,documents,["b","a"],"word",lambda:None,observed)


def ask(send,**extra):
    body=dict(query_text="word",knowledge_base_ids=["kb-a","kb-b"],knowledge_ids=["d1","d2"],
              skip_context_enrichment=True,disable_keywords_match=False,disable_vector_match=True,match_count=20)
    body.update(extra)
    return send("POST","knowledge-bases/kb-a/hybrid-search",json=body)


@pytest.mark.parametrize("change",[
    dict(knowledge_base_ids=["kb-b"]),dict(knowledge_ids=["d1","d3"]),
    dict(skip_context_enrichment=False),dict(disable_vector_match=False),dict(disable_keywords_match=True),
    dict(query_embedding=[]),dict(match_count=21),dict(query_text="another"),dict(unexpected_flag=True)])
def test_reject_extra_or_unscoped_calls_before_transport(live,change):
    requested=[]
    with pytest.raises(ValueError,match="different_request"):
        ask(remote(live,requested,{}),**change)
    assert not requested


def hit(doc,kb):
    return dict(knowledge_id=doc,knowledge_base_id=kb,chunk_metadata={"Evidence":{"Window":"window"}})


def test_transport_once_no_evidence_text_retained(live):
    calls=[]
    observed={}
    send=remote(live,calls,observed,[hit("d1","kb-a")])
    ask(send)
    assert set(observed)=={"ms","ids"} and observed["ids"]==["window"]
    with pytest.raises(ValueError,match="different_request"):
        ask(send)
    assert len(calls)==1


@pytest.mark.parametrize("hits",[[hit("d3","kb-c")],[hit("d1","kb-b")],[hit("d1","kb-a")]*21])
def test_wrong_scope_or_too_many(live,hits):
    observed={}
    with pytest.raises(ValueError,match="wrong_document"):
        ask(remote(live,[],observed,hits))
    assert not observed


def test_control_requires_exact_program(live,monkeypatch,tmp_path):
    m=tmp_path/"code"
    m.write_text("example")
    modules=[SimpleNamespace(__file__=str(m))]
    proof=dict(transport="reconstructed",counts=dict(single=58,denied=3,full=1,pair=1,
        editions=1,anonymous=1,hydrated=131),requests=62,windows=150562,model_calls=0,code=[live.sha(m)])
    stamp=live.key(proof)
    monkeypatch.setattr(live,"CONTROL",stamp)
    live.receipt({stamp:proof},modules)
    m.write_text("changed")
    with pytest.raises(ValueError,match="missing_control"):
        live.receipt({stamp:proof},modules)


@pytest.mark.parametrize("changed",[["b","a"],["a"],["a","a"],[]])
def test_cannot_drop_reorder_or_duplicate_on_readback(live,changed):
    rows=[dict(id=k,text="quote",edition_id="ed",locator=dict(exact="quote",reader_url="/reader")) for k in changed]
    with pytest.raises(ValueError,match="unverified_or_reordered"):
        live.verify_rows(rows,["ed"],["a","b"])

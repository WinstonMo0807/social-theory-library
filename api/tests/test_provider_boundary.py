"""Run the public channel entry with an isolated database and intercepted transports."""
from dataclasses import asdict
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from catalog.services import discovery_projection as dp
from catalog.services.retrieval import weknora as standard
from catalog.services.retrieval.search import retrieve_channel
from tests.test_weknora_standard import book


@pytest.fixture
def route(book, settings, tmp_path, monkeypatch):
    ed, asset, docs, generation, scopes = book
    sources = standard.approved(generation, scopes, ["public"], {})
    kb = str(uuid4())
    binding = {k:dict(source=asdict(s),knowledge=str(uuid4()),chunk=str(uuid4()))
               for k,(s,text) in sources.items()}
    manifest = tmp_path/"manifest.json"
    manifest.write_text(json.dumps(dict(kb=kb,model=generation.config_snapshot["embedding_artifact"],
        version=1,generation=str(generation.pk),bindings=binding)))
    settings.STL_WEKNORA_RECALL = dict(kb=kb,manifest=str(manifest),read_key="fixture")
    settings.MAC_INTELLIGENCE_ENABLED = settings.MAC_KNOWLEDGE_AUXILIARY_ENABLED = False
    first = docs[0]
    ref = dict(id=str(first.pk),source_revision=first.source_revision)
    row = binding[ref["id"]]
    hit = dict(knowledge_id=row["knowledge"],id=row["chunk"],chunk_type="text",start_at=0,
               end_at=len(first.text),content=first.text)
    state = SimpleNamespace(legacy="down",events=[],asset=asset,g=generation,doc=first,kb=kb,ref=ref,
                            answer=[hit],on_search=None,path=manifest)
    def old(method,path,payload=None,**kwargs):
        if method=="GET":
            state.events.append("check_legacy")
            assert path=="/indexes/"+generation.uid
            if state.legacy=="down":
                raise dp.DiscoveryIndexError("index_missing")
            return {"uid":generation.uid if state.legacy=="ok" else "unrelated"}
        assert method=="POST" and path=="/indexes/"+generation.uid+"/search"
        state.events.append("legacy_dense" if "vector" in payload else "legacy_keyword")
        return {"hits":[ref]}
    def request(self,method,path,**kwargs):
        assert method=="POST" and path==f"knowledge-bases/{kb}/hybrid-search"
        data = kwargs["json"]
        assert set(data["knowledge_ids"]) == {r["knowledge"] for r in binding.values()}
        state.events.append("keyword" if data["disable_vector_match"] else "vector")
        if state.on_search:
            state.on_search()
        return {"data":state.answer}
    def query(q="原话", *, channel="passages", context=None, **filters):
        filters.setdefault("_keyword_only",True)
        return retrieve_channel(q,channel,filters,["public"],request_context=context)
    state.query=query
    monkeypatch.setattr(dp,"meili",old)
    monkeypatch.setattr(standard.Standard,"request",request)
    return state


def test_serving_entry_standard_does_not_require_legacy_transport(route):
    result=route.query()
    assert route.events == ["keyword"]
    assert result["index_uid"]=="weknora:"+route.kb
    assert result["version"]==str(route.g.pk)
    assert [r["text"] for r in result["rows"]]==[route.doc.text]
    assert not any(w["code"]=="index_identity_drift" for w in result["warnings"])


def test_serving_quote_preserves_checked_anchor_without_an_index_request(route):
    result=route.query("“"+route.doc.text+"”")
    assert route.events == []
    assert result["index_uid"]=="stl-literal:"+str(route.g.pk)
    assert result["rows"][0]["text"]==route.doc.text


@pytest.mark.parametrize("legacy", ["down","wrong","ok"])
def test_legacy_probe_required_after_standard_timeout(route,legacy):
    route.legacy=legacy
    def fail():
        raise httpx.ReadTimeout("private failure")
    route.on_search=fail
    result=route.query()
    codes=[w["code"] for w in result["warnings"]]
    assert route.events == ["keyword","check_legacy"] + (["legacy_keyword"] if legacy=="ok" else [])
    assert "weknora_fallback" in codes and "private failure" not in str(result)
    if legacy=="ok":
        assert result["rows"][0]["id"]==route.ref["id"]
    else:
        assert not result["rows"] and "index_identity_drift" in codes


@pytest.mark.parametrize("channel",["passages","curation","entities"])
def test_other_consumers_still_require_legacy_index(route,channel):
    result=route.query(channel=channel,_baseline=True)
    assert route.events==["check_legacy"] and result["rows"]==[]
    assert "index_identity_drift" in [w["code"] for w in result["warnings"]]


def test_broken_binding_requires_verified_fallback(route):
    route.path.write_text("{}")
    result=route.query()
    assert route.events==["check_legacy"] and not result["rows"]
    assert {"weknora_fallback","index_identity_drift"} <= {w["code"] for w in result["warnings"]}


def test_no_eligible_source_does_not_call_an_engine(route):
    route.asset.access_status="private"
    route.asset.save(update_fields=["access_status"])
    assert not route.query()["rows"]
    assert route.events==[]


@pytest.mark.parametrize("empty",[False,True])
def test_midflight_withdrawal_must_not_fallback_on_stale_scope(route,empty):
    route.legacy="ok"
    def withdraw():
        route.asset.access_status="private"
        route.asset.save(update_fields=["access_status"])
    route.on_search=withdraw
    if empty:
        route.answer=[]
    result=route.query()
    assert not result["rows"] and route.events==["keyword"]
    assert "provider_scope_changed" in [w["code"] for w in result["warnings"]]


def test_legitimate_empty_hits_do_not_trigger_second_recall(route):
    route.answer=[]
    result=route.query()
    assert not result["rows"] and route.events==["keyword"]
    assert result["index_uid"]=="weknora:"+route.kb


def test_missing_configuration_retains_original_error_contract(route,settings):
    settings.STL_WEKNORA_RECALL=None
    result=route.query()
    assert not result["rows"] and route.events==["check_legacy"]
    assert "index_identity_drift" in [w["code"] for w in result["warnings"]]


@pytest.mark.parametrize("fault",["none","bad_vector","artifact_changed","timeout","legacy_vector"])
def test_one_forward_per_model_and_question(route,monkeypatch,fault):
    from catalog.services import discovery_inference as inference
    route.g.dimensions=384
    route.g.save(update_fields=["dimensions"])
    route.legacy="ok"
    def model(path,payload,**kwargs):
        route.events.append(path)
        if path=="/normalize":
            return {"texts":payload["texts"]}
        identity=dict(model="model",revision="revision",artifact_id=payload["expected_artifact"])
        if path=="/embed":
            if fault=="timeout":
                raise inference.DiscoveryInferenceError("inference_timeout")
            if fault=="artifact_changed":
                identity["artifact_id"]="unexpected"
            value = 0.0 if fault=="bad_vector" else 1.0
            return dict(identity,dimensions=384,truncated=[False],vectors=[[value]+[0.0]*383])
        assert path=="/rerank" and payload["documents"]==[route.doc.text]
        return dict(identity,windows_executed=1,results=[dict(windows=1,index=0,relevance_score=.8)])
    monkeypatch.setattr(inference,"_request",model)
    def on_search():
        if fault=="legacy_vector" and route.events[-1]=="vector":
            raise httpx.ReadTimeout("temporary")
    route.on_search=on_search
    result=route.query(_keyword_only=False)
    assert [r["id"] for r in result["rows"]]==[route.ref["id"]]
    assert route.events.count("/embed")==1
    assert route.events.count("/rerank")==int(fault!="timeout")
    assert result["retrieval"]["inference"]["calls"]==sum(v.startswith("/") for v in route.events)
    if fault=="none":
        assert route.events==["keyword","/embed","vector","/rerank"]
    elif fault=="legacy_vector":
        assert route.events==["keyword","/embed","vector","check_legacy","/normalize",
                              "legacy_keyword","legacy_dense","/rerank"]
    else:
        assert "vector" not in route.events and "legacy_dense" not in route.events
        assert "dense_unavailable" in [w["code"] for w in result["warnings"]]


def test_alias_withdrawal_stops_later_models_and_other_expansions(route,settings,monkeypatch):
    settings.MAC_INTELLIGENCE_ENABLED = True
    settings.MAC_KNOWLEDGE_AUXILIARY_ENABLED = True
    def withdraw():
        if len(route.events)==2:
            route.asset.access_status="private"
            route.asset.save(update_fields=["access_status"])
    route.on_search=withdraw
    def unexpected(*args,**kwargs):
        pytest.fail("no additional recall after withdrawal")
    monkeypatch.setattr("catalog.services.retrieval.section_recall.scoped_passages",unexpected)
    monkeypatch.setattr("catalog.services.retrieval.published_leads.recall",unexpected)
    result=retrieve_channel("原始问题","passages",{"_keyword_only":True},["public"],
                            expanded=True,aliases=["第一译名","第二译名"])
    assert result["rows"]==[] and route.events==["keyword","keyword"]
    assert any(w["code"]=="provider_scope_changed" for w in result["warnings"])


def test_pinned_generation_replaced_during_request(route):
    route.legacy="ok"
    def retire():
        type(route.g).discovery_objects.filter(pk=route.g.pk).update(status="retired")
    route.on_search=retire
    result=route.query()
    assert route.events==["keyword"] and not result["rows"]
    assert "provider_scope_changed" in [w["code"] for w in result["warnings"]]

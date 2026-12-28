"""Local acceptance checks, synthetic content only. No login, token or external calls."""
from dataclasses import asdict
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from catalog.services.retrieval import weknora as wk
from catalog.services.retrieval.weknora_import import stage_edition
from tests.test_weknora_standard import book


@pytest.fixture
def audit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    import edition_audit
    return edition_audit


@pytest.fixture
def local_edition(book, tmp_path):
    _, _, docs, generation, scopes = book
    sources = wk.approved(generation,scopes,["public"],{})
    stage = tmp_path/"plan.json"
    stage_edition(generation,scopes,stage,guard=lambda:None)
    kb, embedding = str(uuid4()), str(uuid4())
    bindings, catalog, chunks = {}, [], {}
    for key,(source,text) in sources.items():
        knowledge, chunk = str(uuid4()),str(uuid4())
        bindings[key] = dict(knowledge=knowledge,chunk=chunk,source=asdict(source))
        catalog.append(dict(id=knowledge,knowledge_base_id=kb,title="STL-"+key,
            enable_status="enabled",parse_status="completed",type="manual",embedding_model_id=embedding))
        chunks[knowledge] = dict(knowledge_id=knowledge,knowledge_base_id=kb,id=chunk,
            start_at=0,end_at=len(text),chunk_type="text",content=text,content_revision=0,
            index_status="ready",is_enabled=True)
    manifest = dict(version=1,generation=str(generation.pk),bindings=bindings,kb=kb,
                    model=generation.config_snapshot["embedding_artifact"],pending={})
    prior, receipt, copy = tmp_path/"old.json", tmp_path/"new.json", tmp_path/"copy.json"
    prior.write_text(json.dumps(dict(manifest,bindings={})))
    receipt.write_text(json.dumps(manifest))

    def request(method,path,**kwargs):
        assert method == "GET"
        if path.startswith("chunks/"):
            return dict(total=1,data=[chunks[path.split("/")[1]]])
        assert path==f"knowledge-bases/{kb}/knowledge"
        return dict(total=len(catalog), data=catalog)

    client = SimpleNamespace(kb=kb,request=Mock(side_effect=request))
    return SimpleNamespace(client=client,catalog=catalog,chunks=chunks,manifest=manifest,
        args=(client,generation,scopes,stage,receipt,prior,copy,embedding),generation=generation,scopes=scopes)


def test_read_only_replay_checks_all_and_preserves_receipt(audit, local_edition):
    sample = local_edition
    result = audit.verify_edition(*sample.args,guard=lambda:None,batch_size=1)
    assert result["new_verified"] == result["anchors"] == 2
    assert result["replay_writes"] == 0 and result["original_receipts_unchanged"]
    assert audit.reader_readback(sample.manifest,sample.generation,sample.scopes,
                                 guard=lambda:None)["verified"] == 2
    client = audit.ReadOnlyReplay(sample.client,{},lambda:None)
    count = sample.client.request.call_count
    with pytest.raises(wk.Unavailable):
        client.request("POST","knowledge")
    assert count == sample.client.request.call_count


@pytest.mark.parametrize("problem", ["unexpected", "duplicate", "pending", "wrong_model",
                                      "disabled", "changed_text", "offset", "wrong_base"])
def test_read_only_replay_rejects_drift(audit, local_edition, problem):
    sample = local_edition
    c = sample.catalog
    chunk = sample.chunks[c[0]["id"]]
    if problem == "unexpected":
        c[0]["id"] = str(uuid4())
    elif problem == "duplicate":
        c[1] = c[0]
    elif problem == "pending":
        c[0]["parse_status"] = "pending"
    elif problem == "wrong_model":
        c[0]["embedding_model_id"] = str(uuid4())
    elif problem == "disabled":
        chunk["is_enabled"] = False
    elif problem == "changed_text":
        chunk["content"] = "误引"
    elif problem == "offset":
        chunk["start_at"] = 1
    else:
        chunk["knowledge_base_id"] = str(uuid4())
    with pytest.raises(wk.Unavailable):
        audit.verify_edition(*sample.args, guard=lambda:None)


def test_wrong_scope_blocked_before_remote_query(local_edition):
    sample = local_edition
    sample.client.search = Mock()
    with pytest.raises(wk.Unavailable):
        wk.scoped_candidates(sample.client,sample.manifest,"原句",sample.generation,["another"],
                             ["public"],{"_keyword_only":True},{},10)
    sample.client.search.assert_not_called()


def test_probe_distinguishes_empty_response_and_unbound_chunk(audit,local_edition):
    import edition_probe as probe
    sample = local_edition
    bindings = {v["knowledge"]:v for v in sample.manifest["bindings"].values()}
    assert probe.wk_results({"data":None},bindings) is None
    assert probe.wk_results({"data":[]},bindings) == []
    with pytest.raises(wk.Unavailable):
        probe.wk_results({"data":[{"knowledge_id":"unbound"}]},bindings)
    hits = list(sample.chunks.values())
    assert len(probe.wk_results({"data":hits},bindings)) == 2
    with pytest.raises(wk.Unavailable):
        probe.wk_results({"data":[dict(hits[0],end_at=1)]},bindings)


@pytest.mark.parametrize("pair", ['""','“”'])
def test_explicit_quote_uses_only_current_verified_text_before_truncation(local_edition, pair):
    sample = local_edition
    sample.client.search = Mock(side_effect=AssertionError("unexpected remote request"))
    source = next(iter(sample.manifest["bindings"].values()))["source"]
    text = wk.DiscoveryDocument.objects.get(pk=source["document"]).text

    def query(phrase, scopes):
        return wk.scoped_candidates(sample.client, sample.manifest, pair[0]+phrase+pair[1],
                                    sample.generation,scopes,["public"],{},{},20)
    result = query(text,sample.scopes)
    assert not result["dense"] and result["index_uid"] == "stl-literal:"+str(sample.generation.pk)
    assert [r["text"] for r in result["sparse"]] == [text]
    with pytest.raises(wk.Unavailable):
        query(text+"另一句",sample.scopes)
    with pytest.raises(wk.Unavailable):
        query(text,["missing"])
    source["anchor_hash"] = "0"*64
    with pytest.raises(wk.Unavailable):
        query(text,sample.scopes)
    sample.client.search.assert_not_called()


def test_explicit_quote_leaves_natural_and_compound_questions_alone():
    for text in ("未完成的说法", "谁说的“六次”？", '“甲”与“乙”', '"A" OR "B"', '“ ”'):
        assert wk._explicit_quote(text) is None
    assert wk._explicit_quote('  “ 甲  乙 ” ') == ' 甲  乙 '


def test_probe_preserves_internal_quotation_marks(audit):
    import edition_probe as probe
    for phrase in ('原话”后补说', 'a " b', '普通内容'):
        for index in (0,1):
            assert wk._explicit_quote(probe.quote_query(phrase,index)) == phrase
    with pytest.raises(wk.Unavailable):
        probe.quote_query('两类“引号"混合',0)


def test_rerank_cutoff_and_same_probe_comparison(audit):
    import edition_probe as probe
    rows = [dict(route=route,ordinal=i,status="ok",rank=rank,verified=10,ms=1)
            for route,values in (("wk_hybrid",[10,1,0,0]),("wk_rerank",[1,0,2,0]))
            for i,rank in enumerate(values)]
    assert probe.summarize(rows)["wk_rerank"]["top20"] is None
    def paired(data,cutoff=10):
        return probe.paired_hits(data,"wk_hybrid","wk_rerank",cutoff)
    assert paired(rows) == dict(left="wk_hybrid",right="wk_rerank",cutoff=10,n=4,
                               left_only=1,right_only=1,both=1,neither=1)
    for broken in (rows[:-1],rows+rows[:1],[dict(rows[0],status="timeout"),*rows[1:]]):
        with pytest.raises(wk.Unavailable):
            paired(broken)
    with pytest.raises(wk.Unavailable):
        paired(rows,20)


def test_keyword_trial_attributes_only_identifiable_failures(audit):
    import keyword_trial as trial
    ids = [str(i).zfill(3) for i in range(500)]
    chunks = {k:k for k in ids}
    classify = trial.diagnose
    assert classify(ids[:20], ids[:90], chunks, ["033"]) == "id_tie_within_window"
    assert classify(ids[1:21], ids[:130], chunks, ["000"]) == "missing_before_final_sort"
    assert classify(ids[:20], ids[:150], chunks, ["101"]) == "pool_or_tie"
    assert classify(ids[:20], ids, chunks, ["601"]) == "absent_at_cap"
    assert classify(ids[:20], ids[:50], chunks, ["100"]) == "absent_in_wide_response"
    assert classify(ids[:20][::-1], ids[:90], chunks, ["050"]) == "unresolved_order"
    assert classify(ids[:20], ids, chunks, ["003"]) == "returned"
    with pytest.raises(wk.Unavailable):
        classify(["501"],ids,chunks,["004"])
    with pytest.raises(wk.Unavailable):
        trial.rank(["002","002"],["002"])


def test_keyword_trial_rejects_incompatible_and_duplicate_checkpoints(audit, tmp_path):
    import keyword_trial as trial
    path = tmp_path/"online.jsonl"
    row = dict(stamp="stamp1", route="native", key="sample", ids=["001"], status="ok")
    trial.append(path,row)
    assert trial.current(path,"stamp1")["sample","native"] == row
    with pytest.raises(wk.Unavailable):
        trial.current(path,"stamp2")
    trial.append(path,row)
    with pytest.raises(wk.Unavailable):
        trial.current(path,"stamp1")
    with pytest.raises(wk.Unavailable):
        trial.score(tmp_path,"stamp1",{}, {}, [])


def test_keyword_trial_missing_route_stops_before_gold(audit, tmp_path, monkeypatch):
    import keyword_trial as trial
    reads = []
    def read_public_questions(base,name):
        reads.append(name)
        assert name == "questions"
        return {"questions":[dict(key="q",text="读者的问题",group="topic")]}, "stamp"
    monkeypatch.setattr(trial,"sealed",read_public_questions)
    with pytest.raises(wk.Unavailable):
        trial.score(tmp_path,"stamp",{}, {}, [])
    assert reads == ["questions"]


def test_keyword_trial_empty_is_not_null_and_title_is_not_evidence(audit, tmp_path, monkeypatch):
    import keyword_trial as trial
    def fixture(base,name):
        if name=="questions":
            return {"questions":[dict(key="q",text="老做法还在",group="spoken")]}, "stamp"
        return {"q":["doc"]}, "gold"
    monkeypatch.setattr(trial,"sealed",fixture)
    for route in trial.ROUTES:
        file = "replay.jsonl" if route.startswith("patched") else "online.jsonl"
        trial.append(tmp_path/file,dict(stamp="stamp",key="q",route=route,ids=[],status="null"))
    with pytest.raises(wk.Unavailable):
        trial.score(tmp_path,"stamp",{"doc":(None,"旧制度")} , {}, [])
    values=trial.wording(tmp_path,"stamp",{"doc":(None,"旧制度")})
    assert values["spoken"]["absent_without_shared_pair"]==1

import copy
from pathlib import Path

import pytest

from catalog.services.academic_notebook import Notebook
from catalog.services.academic_reading import digest
from catalog.services.retrieval import source_reading as sr
from tests.test_academic_reading import volume


def sample():
    text="周岚认为，仅在争端早期，调停不会加剧冲突。"
    book=volume("上文。"+text+"下文。")
    ref=book.evidence([(1,3,3+len(text))])
    request,shape=sr.prepare(book,ref,["周岚","陈宁"])
    key=digest([sr.VERSION,"m",ref["id"],sr.INSTRUCTION,request,shape])
    raw=dict(kind="理论限定",voice="被引学者",speaker="p0",mode="转述",
             attitude="未明",limit=2,limit_kind="成立条件",polarity="否定",
             statement="周岚认为，只有在争端早期，调停不会加剧冲突。")
    return book,ref,request,raw,"m",key


def test_source_reading_separates_polarity_and_narrator_and_retracts_scope():
    book,proof,request,raw,model,key=sample()
    assert request["people"]=={"p0":"周岚"} and request["before"]=="上文。"
    out=sr.project(book,proof,request,raw,model,key,people=["周岚","陈宁"])
    unit=out["unit"]
    assert unit["stance"]=="否定" and unit["speech"]["mode"]=="转述"
    assert unit["speech"]["narrator_attitude"]=="未明" and not unit["speech"]["support_confirmed"]
    assert unit["speaker"]=="周岚" and unit["scope"]=="仅在争端早期，"
    assert unit["review_flags"] and "incomplete_reading" in unit["review_flags"]
    facet,=unit["facets"]
    assert book.verify(facet["ref"])==["仅在争端早期，"]
    notebook=Notebook([unit],{"e":book})
    assert not notebook.graph.collection(kind="reading_lead")
    assert not Notebook([unit],{"e":book},withdrawn=[facet["ref"]["id"]]).graph.nodes
    assert unit["id"] in notebook.notes
    opposed=sr.project(book,proof,request,dict(raw,attitude="反对"),model,key,people=["周岚"])
    assert opposed["unit"]["id"]!=unit["id"] and opposed["unit"]["stance"]=="否定"
    assert "check_narrator_attitude" in opposed["flags"]


@pytest.mark.parametrize("field,value",[
    ("limit",True),("limit",0.0),("limit",4),("speaker","p1"),("speaker","陈宁"),
    ("statement"," "),("mode","直接支持"),("voice","译本"),("attitude","肯定")])
def test_unbound_selections_rejected(field,value):
    args=list(sample())
    args[3][field]=value
    with pytest.raises(ValueError):
        sr.project(*args,people=["周岚"])


def test_recheck_neighbor_changes_and_undetermined_source():
    book,proof,request,raw,model,key=sample()
    changed=copy.deepcopy(request)
    changed["after"]="他人附加的断言。"
    with pytest.raises(ValueError,match="changed_input"):
        sr.project(book,proof,changed,raw,model,key,people=["周岚"])
    with pytest.raises(ValueError):
        sr.project(book,proof,request,raw,"different",key,people=["周岚"])
    held=sr.project(book,proof,request,dict(raw,kind="待辨"),model,key,people=["周岚"])
    assert held["state"]=="needs_context" and held["unit"] is None
    flags=sr.audit("张某认为，只有在当地，这种关系才不会出现。",
                   dict(raw,voice="作者",mode="自述",limit=0,polarity="肯定"))
    assert {"possible_report","possible_limit","recheck_negation"}<=set(flags)


def test_artificial_pairs_decouple_expected_labels_and_source(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_voice_control import contrasts
    seen=set()
    for name,pair in contrasts():
        assert len(pair)==2 and pair[0][1]!=pair[1][1]
        for text,expected in pair:
            request,shape=sr.packet(text,people=["陈宁","何平","周岚"])
            assert set(request)=={"before","focus","after","people"}
            assert "".join(t for _,t in request["focus"])==text and digest(request) not in seen
            seen.add(digest(request))
            for k,v in expected.items():
                if k=="speaker":
                    assert v in request["people"].values()
                else:
                    assert v in shape["properties"][k]["enum"]
    assert len(seen)==16


def test_voice_first_read_rejects_foreign_incomplete_or_overwritten_ratings(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import voice_review as vr
    value=dict(id="r1",voice="作者",mode="自述",polarity="肯定",attitude="未明",speaker="0",
               seconds=18.2,page=True,limit=0)
    valid=vr.decision("r1",value,[-1,0,1],{})
    assert not valid["adjudicated"] and valid["state"]=="individual"
    for changed in [dict(limit=2),dict(page=False),dict(limit=True),dict(id="other"),
                    dict(seconds=float("nan")),dict(role="expert"),dict(polarity="不赞同"),dict(speaker="p0")]:
        with pytest.raises(ValueError):
            vr.decision("r1",dict(value,**changed),[-1,0,1],{})
    receipt=tmp_path/"initial.jsonl"
    vr.record_first(receipt,valid)
    vr.record_first(receipt,valid)
    with pytest.raises(ValueError):
        vr.record_first(receipt,dict(valid,polarity="否定"))
    assert len(receipt.read_text().splitlines())==1 and vr.last(receipt)==valid
    assert not receipt.stat().st_mode & 0o077


def test_batch_wait_only_uses_an_idle_runtime_and_obeys_pause(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_voice_cycle import cooldown
    samples=iter([False,True])
    elapsed=[]
    cooldown(lambda:None,lambda:next(samples),elapsed.append)
    assert elapsed==[3]
    with pytest.raises(InterruptedError,match="busy"):
        cooldown(lambda:None,lambda:False,elapsed.append)
    assert sum(elapsed)==75
    def stop():
        raise InterruptedError("operator")
    with pytest.raises(InterruptedError,match="operator"):
        cooldown(stop,lambda:True,elapsed.append)


def test_report_and_reaction_are_different_source_ranges():
    from catalog.services.retrieval import speech_evidence as se
    text="在与钱某的争论中，学者王某指出：“证据并不充分”，我反对这种解释。"
    v=volume("导言。"+text)
    proof=v.evidence([(1,3,3+len(text))])
    original=dict(voice="作者",speaker="钱某",mode="自述",polarity="肯定")
    row,=se.inspect(v,proof,["钱某","王某"],draft=original)
    assert row["voice_hint"]=="被引学者" and row["mode_hint"]=="引语"
    assert set(row["flags"])=={"mode_conflict","voice_conflict","name_conflict","negative_marker"}
    evidence={k:v.verify(ref)[0] for k,ref in row["evidence"].items()}
    assert evidence==dict(speaker="王某",reporting="指出",proposition="“证据并不充分”",
                          negative="并不",reaction="，我反对")
    assert original["speaker"]=="钱某"
    with pytest.raises(ValueError,match="evidence_changed"):
        se.inspect(volume("导言。"+text,rev="changed"),proof,["王某"])


def test_unknown_speaker_or_quoted_term_does_not_bind_a_person():
    from catalog.services.retrieval import speech_evidence as se
    for text in ["王某的报告没有说明这一问题。","王某说明了问题。","王某认为“分歧”这个说法有待讨论。",
                 "王某写道：“调查尚未完成。","这句话的原文是“当时，我认为应该等待”。"]:
        assert not se.frames(text,["王某"])
    result,=se.frames("受访者李某说：“我没见过他。”",["李某"])
    assert result["voice"]=="受访者" and result["mode"]=="引语"
    assert se.frames("编者注：该章译自法文。",[])[0]["voice"]=="编者"


def test_input_ablation_preserves_focus_and_hides_answers(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_voice_inputs import display
    x,shape=sr.packet("我认为，把两者视为相同没有依据。")
    for arm,extra in [("options",{"可选值"}),("whole",{"原句"}),("both",{"可选值","原句"})]:
        body=display(x,shape,arm)
        assert all(body[k]==v for k,v in x.items()) and set(body)-set(x)==extra
        if "原句" in body:
            assert body["原句"]=="我认为，把两者视为相同没有依据。"


def test_new_voice_material_is_disjoint_and_blind(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_voice_validation import cases
    from d2_voice_control import contrasts
    from d2_voice_cycle import Treatment
    from types import SimpleNamespace
    old={text for _,pair in contrasts() for text,_ in pair}
    seen=set()
    client=SimpleNamespace(identity="installed",next=lambda job,key,body,shape,scope:body)
    experiment=Treatment(client,"options")
    for _,pair in cases():
        for text,expected in pair:
            assert text not in old|seen
            seen.add(text)
            data,shape=sr.packet(text,people=("丁澜","吴原","顾茗","沈青"))
            packet=experiment.next("test","key",data,shape,lambda:None)
            assert packet["focus"]==data["focus"] and set(packet)-set(data)=={"可选值"}
            assert packet["可选值"]=={k:v["enum"] for k,v in shape["properties"].items() if "enum" in v}
            assert digest([client.identity,data])!=digest([experiment.identity,data])
    assert len(seen)==12


def test_only_visible_personal_first_readings_affect_resume(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import voice_review as vr
    monkeypatch.setattr(vr.desk,"BASE",tmp_path)
    visible=[(0,dict(edition="A")),(1,dict(edition="B")),(2,dict(edition="C"))]
    ids,done=vr.progress(visible,"alice")
    assert not done and vr.next_position(3,done,-1)==0
    for i in (0,2):
        vr.record_first(tmp_path/("voice-first-"+ids[i]+".jsonl"),
                        dict(plan=vr.PLAN,id=ids[i],page=True,state="individual",adjudicated=False))
    assert vr.progress(visible,"alice")== (ids,{0,2})
    assert vr.next_position(3,{0,2},2)==1 and vr.next_position(3,{0,1,2},0) is None
    assert not vr.progress(visible,"bob")[1]
    assert vr.progress(visible[1:],"alice")== (ids[1:],{1})
    assert not vr.progress([(0,dict(edition="A",page=2))],"alice")[1]


def test_machine_projection_is_hidden_then_bound_to_reply_page_and_fields(monkeypatch,tmp_path):
    import json
    import os
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import voice_review as vr
    monkeypatch.setattr(vr.desk,"BASE",tmp_path)
    dest=tmp_path/"artifacts"
    dest.mkdir(mode=0o700)
    def store(body,key=None):
        key=key or digest(body)
        with open(dest/(key+".json"),"x",opener=lambda path,flags:os.open(path,flags,0o600)) as f:
            json.dump(dict(body=body,key=key,digest=digest(body)),f)
        return key
    book,proof,request,raw,model,key=sample()
    plan=store(dict(model=model))
    monkeypatch.setattr(vr,"PLAN",plan)
    args=(0,book,proof,request,["周岚","陈宁"],key)
    def report(stamp):
        record=store(dict(plan=plan,submitted=False,edition=book.source["edition"],proof=proof,
                          input=key,reply=stamp,output=sr.project(book,proof,request,raw,model,key,people=args[4])))
        return store(dict(plan=plan,samples=[record],publication_eligible=False,retrieval_eligible=False))
    monkeypatch.setattr(vr,"REPORT",report("0"*64))
    assert vr.compare(*args,None) is None
    store(raw,key)
    saved=dict(raw,mode="自述",speaker="unresolved",limit=-1)
    with pytest.raises(ValueError):
        vr.compare(*args,saved)
    monkeypatch.setattr(vr,"REPORT",report(digest(raw)))
    model_draft=vr.compare(*args,saved)
    assert model_draft["differences"]==["mode","speaker","limit"]
    assert model_draft["fragments"][0]["speaker"]=="周岚" and model_draft["speaker"]=="周岚"
    with pytest.raises(ValueError):
        vr.compare(0,book,book.evidence([(1,0,3)]),*args[3:],saved)


def test_runtime_rss_distinguishes_daemon_worker_and_unrelated_jobs(monkeypatch,tmp_path):
    import json
    import os
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import compilation_status as panel
    data="""10 1 38 /tmp/a b/Ollama
    11 10 5711 /tmp/a b/llama-server
    15 10 285 /tmp/a b/ollama
    12 1 4351 /opt/llama-server
    13 10 90 /bin/other"""
    assert panel.model_rss(data)==dict(servers=[38*1024],workers=[285*1024,5711*1024])
    assert panel.model_rss("") is None
    path=tmp_path/"model.jsonl"
    assert panel.usage(tmp_path) is None
    with open(path,"x",opener=lambda p,f:os.open(p,f,0o600)) as stream:
        for n in range(101):
            print(json.dumps(dict(complete=n!=100,prompt=10,generated=5 if n!=100 else None,
                                  private="never return")),file=stream)
    assert panel.usage(tmp_path)==dict(records=100,incomplete=1,unknown=1,tokens=1485)


def test_call_cost_requires_unique_complete_and_ordered_observations(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_voice_audit import match
    events=[dict(job="one",key="a",status="started",at="1970-01-01T00:00:10+00:00"),
            dict(job="one",key="a",status="saved",at="1970-01-01T00:00:12+00:00",digest="x")]
    log=dict(at=12.1,ms=2000,prompt=3,generated=4,complete=True,stop="stop",model="m")
    expected={"a":("one","arm","x")}
    result=match(events,[log],expected,"m")
    assert result["groups"]["arm"]==result["total"]==dict(calls=1,ms=2000,p50=2000,p95=2000,
                                                           prompt=3,generated=4)
    for logs in [[],[log,log],[dict(log,ms=5500)],[dict(log,complete=False)],[dict(log,model="y")]]:
        with pytest.raises(ValueError):
            match(events,logs,expected,"m")
    with pytest.raises(ValueError):
        match(events+events,[log],expected,"m")


def test_cannot_infer_speaker_recall_from_missing_selections(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_voice_check import attribution_counts
    raw=dict(speaker="0")
    request,_=sr.packet("这是一种对照读法。",before="钱某认为，",people=["钱某"])
    a=attribution_counts(request,raw,["钱某"])
    assert a["nearby_only"]==1 and a["any_option"]==0
    request,_=sr.packet("本文考察钱某的作品。",people=["钱某"])
    b=attribution_counts(request,raw,["钱某"])
    assert b["any_option"]==1 and b["unselected_pattern"]==0
    request,_=sr.packet("钱某指出应保留例外。",people=["钱某"])
    c=attribution_counts(request,raw,["钱某"])
    assert c["any_option"]==1 and c["unselected_pattern"]==1


def test_name_probe_is_deterministic_prefers_distinct_books_and_never_repeats_source(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_voice_named import select
    rows=[dict(work=i//2,proof=i,options=1+i%2,rank=i) for i in range(24)]
    selected=select(rows)
    assert selected==select(list(reversed(rows)))
    assert len({r["work"] for r in selected})==len(selected)==8
    assert {r["options"] for r in selected}=={1,2}
    assert len(select([*rows[:5],*rows[:5]]))==5


@pytest.mark.parametrize("speaker,status",[("p0","same_text"),("0","omitted")])
def test_review_requires_both_readings_and_each_text_span(speaker,status):
    from catalog.services.retrieval import speech_links as links
    book,proof,request,raw,model,key=sample()
    raw=dict(raw,speaker=speaker)
    linked=links.bind(book,proof,request,raw,model,key,["周岚","陈宁"])
    row,=links.reviews(book,linked)
    assert row["comparison"]==status
    assert not row["confirmed"] and not row["publication_eligible"] and not row["retrieval_eligible"]
    assert linked["output"]["unit"]["speaker"]==request["people"].get(speaker,"")
    for rid in [*linked["proofs"],*row["parents"]]:
        assert not links.reviews(book,linked,withdrawn=[rid])
    assert links.reviews(book,linked)==[row]
    bad=copy.deepcopy(linked)
    bad["proofs"][row["spans"]["speaker"]]=proof
    with pytest.raises(ValueError):
        links.reviews(book,bad)

from copy import deepcopy
from pathlib import Path

import pytest

from catalog.services.retrieval import discourse_reading as dr
from .test_academic_reading import guard, volume


def label(**kwargs):
    return {"功能":["理论命题"],"声音":"作者","极性":"肯定","承接":"无","理由":"",**kwargs}


def sample(*texts,labels=None,people=()):
    book=volume(*texts)
    plan=book.plan(guard)
    data,proofs=dr.prepare(book,plan,0)
    blocks=list(dr.portions(data))
    responses=[dict(input=dr.identity(b,book,plan["parts"][0],"m"),model="m",
                    reply={str(i): (labels or {}).get(i,label()) for i,_,_ in b["focus"]}) for b in blocks]
    r=dr.read(book,plan,0,"m",responses,people)
    return book,plan,proofs,responses,r


def test_portions_do_not_drop_prior_or_later_slots():
    book,plan,refs,answers,row=sample("第一组材料。"*11,"第二组材料。"*6)
    assert len(answers)==3 and len(refs)==17
    data,_=dr.prepare(book,plan,0)
    sections=list(dr.portions(data))
    assert sections[1]["before"]=="第一组材料。"
    assert sections[1]["after"]=="第二组材料。"
    assert [v["proof"] for v in row["records"]]==[v["id"] for v in refs.values()]
    with pytest.raises(ValueError,match="incomplete_part"):
        dr.read(book,plan,0,"m",answers[:-1])
    with pytest.raises(ValueError,match="stale_input"):
        dr.read(book,plan,0,"different",answers)
    with pytest.raises(ValueError,match="stale_input"):
        dr.read(book,plan,0,"m",answers[::-1])


@pytest.mark.parametrize("reply",[
    {},{"2":label()}, {"1":label(功能=["理论命题","待补读"])},
    {"1":label(功能=[])},{"1":label(功能=["理论命题"]*2)},{"1":label(声音="读者")},
    {"1":label(原文="不许补写")},{"1":label(承接="承继")},{"1":label(极性="一定")},
    {"1":label(理由="字"*73)}])
def test_no_fabricated_or_missing_slots(reply):
    with pytest.raises(ValueError):
        dr.validate({"focus":[[1,1,"原句。"]]},reply)


def test_marker_is_not_a_judgment():
    book,_,refs,_,row=sample("学者林青指出，这并非普遍规律。仅限于这些样本。",
        labels={2:label(功能=["理论限定","论证依据"],承接="限定",理由="第二句只指这些样本")},
        people=("林青",))
    links=dr.project(book,[row])
    a,b=links.collection(kind="discourse")
    assert a["frames"] and a["voice"]=="作者" and a["polarity"]=="肯定"
    assert {"other_voice","verify_attribution","possible_polarity_conflict"}<=set(a["review_flags"])
    assert "check_limits" in b["review_flags"]
    edge,=links.collection(kind="relation")
    assert (edge["subject"],edge["predicate"],edge["target"])==(b["id"],"qualifies",a["id"])
    assert edge in links.backlinks(a["id"])
    assert len(links.collection(kind="wiki_block"))==3
    assert all(not n["retrieval_eligible"] and not n["publication_eligible"] for n in links.nodes.values())
    gone=dr.project(book,[row],withdrawn=[refs[1]["id"]])
    assert len(gone.nodes)==2 and b["id"] in gone.nodes and not gone.backlinks(a["id"])
    assert links.affected([a["proof"]])==links.nodes.keys()-gone.nodes.keys()
    assert dr.project(book,[row]).nodes==links.nodes


def test_missing_reason_and_window_boundary_are_open():
    book,_,_,_,r=sample("这组材料是一项例外。它解释了差异。应另作分析。",
        labels={1:label(承接="反驳",理由="有一项例外"),2:label(承接="解释"),
                3:label(功能=["待补读"],承接="支持",理由="需要核查")})
    assert [z["reason"] for z in r["unresolved"]]==["before_window","missing_basis","incomplete_endpoint"]
    assert not dr.project(book,[r]).collection(kind="relation")


def test_rebinding_and_withdrawal_do_not_trust_archived_text():
    book,_,_,_,r=sample("本章解释差异。此处只讨论一种情况。",
                        labels={2:label(承接="限定",理由="限定讨论范围")})
    with pytest.raises(ValueError,match="stale_reading"):
        dr.project(volume("本章解释差异。此处只讨论一种情况。",rev="new"),[r])
    with pytest.raises(ValueError):
        dr.project(book,[r,r])
    for edit in (dict(owner="private"),dict(publication_eligible=True),dict(voice="受访者")):
        copy=deepcopy(r)
        copy["records"][0].update(edit)
        with pytest.raises(ValueError):
            dr.project(book,[copy])
    copy=deepcopy(r)
    copy["records"][-1]["reason"]="替换解释"
    with pytest.raises(ValueError):
        dr.project(book,[copy])
    copy=deepcopy(r)
    next(iter(copy["proofs"].values()))["segments"][0]["start"]+=1
    with pytest.raises(ValueError):
        dr.project(book,[copy])


def test_new_study_does_not_credit_wider_ann_to_b(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_third import hits
    from d2_third_review import trace
    target=dict(edition="e",rev="r",asset="a",segments=[dict(page_number=1,start=3,end=7)])
    origin=dict(passage=target,line=target)
    proof=dict(target,revision="r")
    other=dict(proof,edition="other")
    ids=[str(i) for i in range(100)]
    row=dict(ids=dict(native_dense=ids,dense=ids[:-1]+["x"],s_dense=[],s_sparse=[],s_contextual=[],
                      original=[],patched=[],native=ids,S_pool=[],W_pool=[],D_pool=["x"]),
             refs={**dict.fromkeys(ids,other),"x":proof},arms=dict(A=[],B=[],C=[],D=["x"]),entered=["x"])
    facts=hits(row,origin)
    assert not facts["B"]["raw"] and facts["C"]["raw"] and not facts["C"]["pool"]
    data=trace(row,origin,facts)
    assert data["wide_gain"]==data["D_gain"]==data["C_lost_before_pool"]==1
    assert data["D_lost_before_pool"]==0
    row["ids"]["native_dense"].pop()
    with pytest.raises(ValueError):
        hits(row,origin)

def pair_fixture():
    from catalog.services.retrieval import discourse_notes as dn
    a="这是首项判断。"*4
    b="仅限于这些样本。"*4
    book=volume(a,b,headings=[dict(id="h",page=1,start=0,order=1)])
    plan=book.plan(guard,32)
    readings=[]
    for i in [0,1]:
        data,_=dr.prepare(book,plan,i)
        block,=list(dr.portions(data))
        handle=dr.identity(block,book,plan["parts"][i],"m")
        answer=dict(input=handle,model="m",reply={str(k):label() for k,_,_ in block["focus"]})
        readings.append(dr.read(book,plan,i,"m",[answer]))
    args=(book,plan,[0,1],readings,"m")
    data,_,handle,_=dn.prepare(*args)
    assert len(data["原句"])>=6
    reply=dict(问题="适用范围是什么？",释义="提出带限制的判断。",类别="理论限定",声音="作者",
               极性="肯定",适用范围="这些样本",依据=["1"],限定=["6"],异议=[],待查="复核主体")
    return dn,args,dict(model="m",input=handle,reply=reply)


def test_noncontiguous_refs_and_full_context_both_invalidate_note():
    dn,args,answer=pair_fixture()
    unit=dn.bind(*args,answer)["unit"]
    assert unit["question_source"]=="machine"
    assert [e["role"] for e in unit["evidence"]]==["supports","qualifies"]
    graph=dn.project(*args,answer)
    assert len(graph.backlinks(unit["id"]))==1
    assert not graph.collection(kind="reading_lead")
    assert "revisit_omitted_context" in unit["review_flags"]
    for v in graph.collection(kind="discourse"):
        new=dn.project(*args,answer,withdrawn=[v["proof"]])
        assert unit["id"] not in new.nodes and new.nodes.keys()==graph.nodes.keys()-graph.affected([v["proof"]])
    assert graph.nodes==dn.project(*args,answer).nodes


@pytest.mark.parametrize("change",[dict(限定=["1"]),dict(异议=["0"]),dict(声音="学者"),
                                    dict(依据=[True]),dict(释义="文"*200)])
def test_bad_or_ambiguous_note_sources_are_rejected(change):
    dn,args,answer=pair_fixture()
    answer["reply"].update(change)
    with pytest.raises(ValueError):
        dn.project(*args,answer)


def test_no_claim_when_the_text_is_insufficient_or_order_changes():
    dn,args,answer=pair_fixture()
    answer["reply"]["依据"]=[]
    assert "unit" not in dn.bind(*args,answer)
    assert not dn.project(*args,answer).collection(kind="理论限定")
    with pytest.raises(ValueError,match="changed_windows"):
        dn.project(*args[:3],args[3][::-1],"m",answer)
    with pytest.raises(ValueError,match="changed_note_request"):
        dn.project(*args,dict(answer,input="other"))

def test_conflicting_status_isolated_without_relabeling_or_generating_edges():
    book,plan,refs,answers,_=sample("最初的判断。接着是另一判断。第三项支持第二项。",
        labels={3:label(承接="支持",理由="以第三项为依据")})
    data,_=dr.prepare(book,plan,0)
    answers[0]["reply"]["2"].update(功能=["待补读","解释过程"],承接="反驳",理由="错误")
    original=deepcopy(answers[0])
    held=dr.quarantine(data,answers[0])
    assert answers[0]==original
    assert set(held["held"])=={"2"}
    row=dr.read(book,plan,0,"m",[held])
    assert not dr.project(book,[row]).collection(kind="relation")
    assert row["records"][1]["functions"]==["待补读"]
    assert "incompatible_dispositions" in row["records"][1]["review_flags"]
    assert row["records"][1]["voice"]=="未明"
    assert row["records"][0]["voice"]==row["records"][2]["voice"]=="作者"
    for change in (dict(功能=["解释过程","解释过程"]),dict(声音="未知人"),dict(功能=["待补读","杜撰"])):
        broken=deepcopy(original)
        broken["reply"]["2"].update(change)
        with pytest.raises(ValueError):
            dr.quarantine(data,broken)

def test_failed_model_proposal_can_only_be_seen_as_a_hold():
    dn,args,answer=pair_fixture()
    answer["reply"]["异议"]=["1"]
    data=dn.inspect_note(*args,answer)
    assert data["rejected"]=="ambiguous_roles" and "unit" not in data
    graph=dn.project(*args,answer,inspect_rejected=True)
    assert not graph.collection(kind="理论限定")
    with pytest.raises(ValueError,match="changed_note_request"):
        dn.inspect_note(*args,dict(answer,input="other"))


def test_displayed_choice_protocol_changes_no_evidence(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_discourse_choices import display
    section=dict(focus=[[4,3,"正文。"]],before="前",after="后")
    assert display(dr,section,False)==section
    augmented=display(dr,section,True)
    choices=augmented.pop("可选值")
    assert augmented==section
    assert choices=={"功能":list(dr.FUNCTIONS),"声音":list(dr.VOICES),
                     "极性":list(dr.POLARITY),"承接":list(dr.LINKS)}

def test_pool_trace_requires_exact_replay_to_attribute_a_miss(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_pool_trace import trace
    target=dict(edition="e",rev="r",asset="a",segments=[dict(page_number=1,start=40,end=41)])
    docs=[str(i) for i in range(50)]
    references={k:dict(edition="e",revision="r",asset="a",segments=[
        dict(page_number=1,start=i,end=i+1,content_hash=dr.digest(k))]) for i,k in enumerate(docs)}
    row=dict(refs=references,ids=dict(patched=[],dense=docs,W_pool=docs[:32],D_pool=docs[:32]))
    info=trace(row,target)
    assert info["dense"]==info["fused"]==41 and info["missing"]=="beyond_32"
    row["ids"]["W_pool"].reverse()
    assert trace(row,target)["missing"]=="not_reproduced"


def test_term_coverage_keeps_ambiguous_form_out_of_shared_entities(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_term_coverage import match
    from catalog.services.academic_links import MentionIndex
    from catalog.services.retrieval.report_wiki import ambiguous_forms
    entries=[dict(key=str(i),kind="concept",term=t,target=k) for i,(t,k) in
             enumerate([("惯习","h"),("habitus","h"),("价值","v1"),("价值","v2")])]
    index=MentionIndex(dict(entries=entries))
    ambiguous=ambiguous_forms(index.entries)
    a,conflict=match(index,ambiguous,"惯习与价值",guard)
    b,_=match(index,ambiguous,"habitus",guard)
    assert conflict and a.keys()==b.keys()=={("concept","h")}
    assert not match(index,ambiguous,"habitusword",guard)[0]

def test_online_counters_prove_effective_search_width_and_scope(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))
    from d2_dense_online import counters
    path=tmp_path/"isolated.log"
    prior=b"STL_DENSE_V1 1 628 384 20 128\n"
    path.write_bytes(prior+b"other line\nSTL_DENSE_V1 1 628 384 100 400\n")
    assert counters(path,len(prior))==[(100,400)]
    for sample in ("1 628 384 100 128","1 627 384 20 128","1 628 512 20 128","invalid"):
        path.write_text("STL_DENSE_V1 "+sample+"\n")
        with pytest.raises(RuntimeError):
            counters(path,0)

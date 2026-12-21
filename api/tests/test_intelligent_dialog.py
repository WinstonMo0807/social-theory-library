"""Read-only dialogue, using isolated editorial records and metering."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import pytest

from catalog.models import KnowledgeNode,KnowledgeRelation
from catalog.services import intelligent_answers as qa, intelligent_dialog as dialog
from distribution import edge_budget as ledger, intelligent_budget as budget
from .test_intelligent_answers import api, make_profile, ref, published
from .test_intelligent_citations import article, book, outline_source, QUOTE
from .test_stl_edge_free import guard

pytestmark=pytest.mark.django_db


def node(name,definition):
    return KnowledgeNode.objects.create(canonical_name_zh=name,slug=uuid4().hex,
        node_type="theory_tradition",definition=definition,status="published")


@pytest.fixture
def pair():
    return node("集市研究","观察集市中的季节变化。"),node("渡口研究","关注渡口两岸的日常交往。")


def ask(api,q,code=200,**kwargs):
    return api(q,code,explore=True,section="node",**kwargs)


def test_cross_page_refresh_follow_and_permissions(api,pair,reader_user):
    one,two=pair
    first,last=ref(one,"node"),ref(two,"node")
    q="对比上一页和当前条目，有哪些区别？"
    assert "还没有" in ask(api,q,object=last)["answer"]
    res=ask(api,q,object=last,previous=first)
    assert [r["id"] for r in res["context"]]==[first["id"],last["id"]]
    assert "季节变化" in res["answer"] and "日常交往" in res["answer"]
    assert q in str(res["public_lines"]) and not res["term"]
    other=ask(api,"证据呢？",object=last,pair=[first,last],focus=res["focus"])
    assert other["focus"]=="verify" and len(other["context"])==2
    assert "上一页" not in str(other["public_lines"])
    ask(api,q,403,object=last,previous=first,user=reader_user)
    one.definition="另一个说明。"
    one.save()
    ask(api,q,409,object=last,previous=first,cloud=True,fingerprint=res["fingerprint"])
    one.status="archived"
    one.save()
    ask(api,q,409,object=last,previous=first)


def test_explicit_names_override_previous_selection_and_missing_does_not_borrow(api,pair):
    a,b=pair
    c=node("未选条目","其他材料。")
    current=ref(c,"node")
    res=ask(api,"集市研究与渡口研究有什么区别？",object=current)
    assert {x["label"] for x in res["context"]}=={"集市研究","渡口研究"}
    assert "其他材料" not in str(res)
    unknown=ask(api,"集市研究与河谷研究有什么区别？",object=current)
    assert "河谷研究" in unknown["answer"] and not unknown["public_lines"]
    assert "其他材料" not in str(unknown)
    dup=ask(api,"比较选中的两项，有什么区别？",selected=[current,current])
    assert "同一条记录" in dup["answer"] and not dup["public_lines"]
    assert "选中两项" in ask(api,"比较选中的两项，有什么区别？",object=current)["answer"]


def test_scoped_relations_require_a_valid_anchor(api,pair,article):
    _,_,span,asset,_=article
    left,right=pair
    edge=KnowledgeRelation.objects.create(source_node=right,target_node=left,relation_type="criticizes",
        direction="directed",status="published",evidence_span=span,source_document_revision=span.document_revision)
    q="集市研究和渡口研究之间是否存在继承关系？"
    result=ask(api,q)
    entry=result["edges"][0]
    assert entry["from"]=="渡口研究" and entry["to"]=="集市研究" and entry["type"]=="批判"
    assert entry["source"] and QUOTE in str(result["passages"]) and QUOTE not in str(result["public_lines"])
    reversed_question=ask(api,"集市研究是否批评了渡口研究？")
    assert "方向与提问相反" in reversed_question["answer"]
    assert "方向与提问相反" not in ask(api,"渡口研究是否批评了集市研究？")["answer"]
    assert "不能证实继承" in result["answer"]
    asset.access_status="private"
    asset.save()
    with patch.object(dialog.materials,"indexed_passages",return_value=[]):
        changed=ask(api,q)
        assert not changed["edges"][0]["source"] and QUOTE not in str(changed)
        ask(api,q,409,cloud=True,fingerprint=result["fingerprint"])
        edge.delete()
        assert not ask(api,q)["edges"]


def test_free_question_preview_requires_consent_and_bound_citations(api,pair):
    q="集市研究与渡口研究有什么区别？"
    with patch.object(qa,"model") as model:
        preview=ask(api,q)
        assert not model.called and preview["public_lines"][-2]=="公开问题｜"+q
        ask(api,q,400,cloud=True)
        model.return_value=({"cue":"集市","rows":[1],"text":"集市研究关注季节。"},[])
        assert "draft" not in ask(api,q,cloud=True,fingerprint=preview["fingerprint"])
        model.return_value=({"cue":"季节","rows":[1,2],"text":"集市研究继承了渡口研究。"},[])
        assert "draft" not in ask(api,q,cloud=True,fingerprint=preview["fingerprint"])
        model.return_value=({"cue":"季节","rows":[1,2],"text":"集市研究关注季节变化，渡口研究关注日常交往。"},[])
        res=ask(api,q,cloud=True,fingerprint=preview["fingerprint"])
        assert len(res["citations"])==2 and "日常交往" in res["draft"]
        ask(api,q+"再讲讲",409,cloud=True,fingerprint=preview["fingerprint"])


def test_open_method_question_does_not_send_private_form_or_previous_text(api):
    q="如果只有访谈，怎样设计一个更好的研究？"
    frame={"section":"node","dirty":True,"facts":[{"field":"definition","value":"未发表的访谈笔记"}],"total":0}
    res=ask(api,q,frame=frame)
    assert res["discussion"] and q in str(res["public_lines"]) and "访谈笔记" not in str(res["public_lines"])
    for text in ("只查馆内，"+q,"不要联网，"+q,"私人笔记里的"+q,"账号是某某，"+q):
        r=ask(api,text)
        assert not r["public_lines"] and not r["term"],text
    assert not ask(api,"请直接发布学者档案")["public_lines"]


def test_auto_supplement_only_public_and_report_conflicting_candidate(api):
    obj=make_profile()
    obj.person.death_year=None
    obj.person.save()
    published(obj)
    q="这位学者的生卒年？"
    args={"object":ref(obj),"explore":True}
    with patch.object(qa.references,"lookup",return_value={"links":[{"label":"陈某","text":"陈某","identity":{
            "birthYear":"1903","deathYear":"1983"}}],"manual_links":[],"notes":[]}) as search:
        res=api(q,**args)
        assert res["auto_lookup"] and not search.called
        reply=api(q,online=True,fingerprint=res["fingerprint"],**args)
        assert "1902" in reply["reference"] and "1903" in reply["reference"] and "待补" in reply["reference"]
        obj.person.refresh_from_db()
        assert obj.person.death_year is None and obj.person.birth_year==1902
        assert not api("只在馆内查询生卒年",**args)["auto_lookup"]
        obj.editorial_status="draft"
        obj.save()
        assert not api(q,**args)["auto_lookup"]


def test_dialog_headroom_is_shared_not_a_second_budget(guard):
    for _ in range(41):
        rid=budget.reserve_model("a","dialog")
        budget.settle(rid,"a",{"prompt_tokens":150,"completion_tokens":30})
    assert budget.status("a")["calls"]==40
    assert budget.status("a","dialog")["used"]==budget.status("b")["used"]>0
    day=ledger.today()
    left=budget.DIALOG_LIMIT-budget.MAX_COST
    ledger.save("budget.json",{"schema":1,"day":day,"usage":{str(day):{"ai":1,"ai_units":left,"ai_counted":1}}})
    def use(i):
        try:
            return budget.reserve_model(str(i),"dialog")
        except ledger.BudgetUnavailable:
            return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        success=[r for r in pool.map(use,range(20)) if r]
    assert len(success)==1 and budget.status("other","dialog")["calls"]==0
    with pytest.raises(ledger.BudgetUnavailable):
        budget.reserve_model("other","catalog")
    with pytest.raises(ledger.BudgetUnavailable):
        ledger.reserve("ai",actor="legacy")
    with patch.object(ledger,"today",return_value=day+1):
        assert budget.status("a","dialog")["used"]==0


def test_stop_on_incomplete_or_rate_limited_dialog_ledger(guard):
    ticket=budget.reserve_model("a","dialog")
    budget.settle(ticket,"a",stop=True)
    assert budget.status("other","dialog")["blocked"]
    with pytest.raises(ledger.BudgetUnavailable):
        ledger.reserve("ai",actor="b")
    day=ledger.today()
    for row in ({"ai":1,"dialog":2},{"ai":"1"},{"ai":1,"ai_counted":1,"ai_units":1,"ai_pending":{"a":"dialog"}}):
        ledger.save("budget.json",{"schema":1,"day":day,"usage":{str(day):row}})
        assert budget.status("a","dialog")["calls"]==0
        with pytest.raises(ledger.BudgetUnavailable):
            budget.reserve_model("a","dialog")


def test_real_field_label_reply_needs_exact_own_evidence(api,pair):
    from catalog.services.intelligent_review import parse_model
    import json
    q="集市研究与渡口研究有什么区别？"
    preview=ask(api,q)
    data={"kind":"说明","rows":[1,2],"cue":"定义","text":"集市研究关注季节变化，渡口研究关注日常交往。"}
    def replay(task,rows,*args):
        try:
            return parse_model(task,json.dumps(data),rows),rows
        except ValueError:
            return {},rows
    def answer():
        with patch.object(qa,"model",side_effect=replay):
            return ask(api,q,cloud=True,fingerprint=preview["fingerprint"])
    assert answer()["draft"]==data["text"]
    for text in ("集市研究关注日常交往，渡口研究关注季节变化。","集市研究关注季节变化，渡口研究关注地形变化。",
                 "集市研究关注季节变化，渡口研究不关注日常交往。","集市研究关注季节变化。"):
        for cue in ("定义","季节变化"):
            data.update(cue=cue,text=text)
            assert "draft" not in answer()
    assert not dialog.exact_contrast("集市研究关注季节变化，渡口研究关注日常交往。",[
        {"side":1,"entity":"集市研究","text":"未关注季节变化。"},
        {"side":2,"entity":"渡口研究","text":"日常交往。"}])


def test_pair_queries_are_separate_and_local_constraints_follow_the_comparison(api,pair):
    a,b=pair
    refs=[ref(a,"node"),ref(b,"node")]
    q="证据呢？"
    with patch.object(dialog.materials,"indexed_passages",return_value=[]),patch.object(qa.references,"lookup",
            return_value={"links":[],"manual_links":[dict(label="开放资料",url="https://example.org/")],"notes":[]}) as lookup:
        args=dict(object=refs[1],pair=refs,focus="compare")
        res=ask(api,q,**args)
        assert res["auto_lookup"] and res["extra_terms"]==["渡口研究"]
        result=ask(api,q,**args,fingerprint=res["fingerprint"],online=True)
        assert [c.args[1] for c in lookup.call_args_list]==["集市研究","渡口研究"]
        assert [x["label"] for x in result["manual_links"]]==["开放资料 · 集市研究","开放资料 · 渡口研究"]
        restricted=ask(api,q,**args,keep_local=True)
        assert restricted["keep_local"] and not restricted["auto_lookup"] and not restricted["term"]
        assert not restricted["public_lines"]
        ask(api,q,403,**args,keep_local=True,fingerprint=restricted["fingerprint"],online=True)
        assert lookup.call_count==2


def test_question_in_editor_prioritizes_a_direct_reference_over_filler(api,pair):
    a,b=pair
    with patch.object(dialog.materials,"indexed_passages",return_value=[]):
        res=ask(api,"请查证这个流派的原文依据？",object=ref(a,"node"))
        assert res["auto_lookup"] and res["term"]=="集市研究"
        method=ask(api,"如何比较两个地区的访谈材料？",object=ref(b,"node"))
        assert not method["term"] and not method["subject"] and method["public_lines"]
        assert "渡口" not in str(method["public_lines"])
        res=ask(api,"集市研究与渡口研究有继承关系吗？")
        assert "不能证实继承" in res["answer"]

def test_recover_only_proven_source_when_glm_quotes_question(api,pair):
    import json
    from catalog.services.intelligent_review import parse_model

    def check(q,rows,anchor,text,**context):
        before=ask(api,q,**context)
        raw=json.dumps(dict(kind="说明",rows=rows,cue=anchor,text=text))
        def replay(task,lines,*args):
            try:
                return parse_model(task,raw,lines),lines
            except ValueError:
                return {},lines
        with patch.object(qa,"model",side_effect=replay):
            return ask(api,q,cloud=True,fingerprint=before["fingerprint"],**context)

    previous=ref(pair[1],"node")
    q="如何比较两个地区的访谈材料？"
    text="按同一问题分组，逐项记录地区、受访者背景、回答原话和差异。"
    result=check(q,[1,2],q,text,object=previous)
    assert not result["subject"] and result["draft"]==text
    assert len(result["citations"])==1 and "公开问题" not in result["citations"][0]
    for bad in [q,"个案一定可以推广到总体。",text+"已经证明了。"]:
        assert "draft" not in check(q,[1,2],q,bad)
    for ids in ([2],[1,1],[0,2],[True,2]):
        assert "draft" not in check(q,ids,q,text)
    node("邻里互助","邻居之间临时提供的生活照料，不含按月收取报酬的服务。")
    q="如何界定邻里互助的范围？"
    full="邻里互助指邻居之间临时提供的生活照料，不含按月收取报酬的服务。"
    res=check(q,[1,2],q,full,object=previous)
    assert res["draft"]==full and res["subject"]["label"]=="邻里互助"
    for anchor in (q,"生活照料"):
        assert "draft" not in check(q,[1,2],anchor,"邻里互助指邻居之间临时提供的生活照料。")
        assert "draft" not in check(q,[1,2],anchor,full.replace("不含","包括"))
    q="集市研究与渡口研究有什么区别？"
    contrast="集市研究关注季节变化，渡口研究关注日常交往。"
    res=check(q,[1,2,3],q,contrast)
    assert res["draft"]==contrast and len(res["citations"])==2
    assert "draft" not in check(q,[1,2,3],q,contrast.replace("。","，两者均属于公开问题。"))
    assert "draft" not in check(q,[1,2,3],q,contrast.replace("季节变化","日常交往"))
    assert "draft" not in check(q,[1,3],q,contrast)


def test_standalone_methods_choose_applicable_guidance_without_page_leak(api,pair):
    for q,word in [("资料只有几份口述史，怎样寻找反例？","旁证"),
                   ("我要研究城镇移民的互助网络，怎样设计访谈？","谁在场")]:
        r=ask(api,q,object=ref(pair[0],"node"))
        assert r["context"]==[] and word in r["public_lines"][0]
        assert not r["term"] and "集市研究" not in str(r["public_lines"])
        assert r["public_lines"][-1]=="公开问题｜"+q

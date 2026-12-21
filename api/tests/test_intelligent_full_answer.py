"""End-to-end contract for displaying GLM prose separately from field decisions."""
import json
from unittest.mock import patch

import httpx
import pytest

from catalog import intelligent as ai
from catalog.services import intelligent_long_answer as long
from distribution import edge_budget as ledger, intelligent_budget as budget
from .test_intelligent_answers import api, make_profile, published, ref
from .test_intelligent_dialog import node, pair
from .test_stl_edge_free import guard

pytestmark = pytest.mark.django_db


def ask(api,q,code=200,**kw):
    return api(q,code,section=kw.pop("section","node"),explore=True,full=True,**kw)


def transport(text,limit=False):
    def send(url,content,**options):
        payload=json.loads(content)
        assert payload["task"]=="answer" and len(content)<=2400
        return httpx.Response(200,request=httpx.Request("POST",url),json={
            "text":text,"limited":limit,"usage":{"prompt_tokens":330,"completion_tokens":310,"total_tokens":640}})
    return patch.object(ai.httpx,"post",side_effect=send)


def test_complete_text_and_separate_selection_check(api,pair,reader_user,admin_user):
    a,b=pair
    q="集市研究和渡口研究有哪些不同？"
    args=dict(object=ref(a,"node"))
    res=ask(api,q,**args)
    assert len(res["public_lines"])==4 and "方向｜比较" in res["public_lines"]
    text="集市研究关注季节变化。[1]\n\n"+"渡口研究关注日常交往。[2]"*9+"\n\n因此两者无继承关系。[8]"
    with transport(text) as post:
        ask(api,q,400,**args,cloud=True)
        first=ask(api,q,**args,cloud=True,fingerprint=res["fingerprint"])
        assert first["response"]["text"]==text and "draft" not in first
        assert len(first["response"]["materials"])==2 and len(first["response"]["warnings"])==3
        assert first["prompt_ref"] and first["quota"]["limit"]==10_000
        assert budget.status(admin_user.pk,"answer")["used"]==14
        for key in ("cloud","review_answer"):
            assert ask(api,q,**args,fingerprint=res["fingerprint"],**{key:True})["response"]==first["response"]
        ask(api,q,400,**args,cloud=True,review_answer=True,fingerprint=res["fingerprint"])
        ask(api,q,403,user=reader_user,**args,fingerprint=res["fingerprint"],review_answer=True)
        ask(api,q+"再说",409,**args,fingerprint=res["fingerprint"],review_answer=True)
        b.definition="核对后的新范围。"
        b.save()
        ask(api,q,409,**args,fingerprint=res["fingerprint"],review_answer=True)
        assert post.call_count==1
    a.refresh_from_db()
    assert a.definition=="观察集市中的季节变化。"


def test_public_bio_with_no_private_draft_and_cross_page(api,pair):
    scholar=make_profile()
    published(scholar)
    q="介绍一下这位学者的生平"
    args=dict(section="scholar",object=ref(scholar),
              frame={"section":"scholar","dirty":True,"total":0,"facts":[{"field":"description","value":"私人草稿"}]})
    res=ask(api,q,**args)
    assert "私人草稿" not in str(res["public_lines"]) and "方向｜人物" in res["public_lines"]
    with transport("他在集市调查。[1]\n\n这条材料不能证明他在1990年提出了某个概念。",True):
        result=ask(api,q,**args,cloud=True,fingerprint=res["fingerprint"])
        assert "1990" in str(result["response"]["warnings"]) and result["response"]["limited"]
    follow=ask(api,"他与这个流派是什么关系？",object=ref(pair[0],"node"),previous=ref(scholar))
    assert [v["label"] for v in follow["context"]]==["陈某","集市研究"]
    assert "方向｜谱系" in follow["public_lines"]
    restricted=ask(api,q,**args,keep_local=True)
    assert not restricted["public_lines"]
    ask(api,q,403,**args,keep_local=True,cloud=True,fingerprint=restricted["fingerprint"])
    scholar.short_description="改过的未发表简介"
    scholar.save()
    assert "改过" not in str(ask(api,q,**args)["public_lines"])


def test_continuation_previews_only_prior_approved_question_and_bound_refs(api,pair):
    a,b=pair
    context=[ref(a,"node"),ref(b,"node")]
    q="集市研究和渡口研究有何区别？"
    first=ask(api,q)
    with transport("要看两份材料的收集时间。"):
        full=ask(api,q,cloud=True,fingerprint=first["fingerprint"])
    args=dict(pair=context,focus="compare",prior=full["prompt_ref"])
    follow=ask(api,"反例呢？",**args)
    assert q in str(follow["public_lines"]) and "收集时间" not in str(follow["public_lines"])
    assert not ask(api,"反例呢？",**args,keep_local=True)["public_lines"]
    assert q not in str(ask(api,"反例呢？",**{**args,"pair":context[::-1]})["public_lines"])


def test_unavailable_truncated_and_unsafe(api,pair):
    q="如何比较两地的访谈材料？"
    first=ask(api,q)
    assert first["public_lines"][0]=="方向｜方法"
    with transport("<think>private</think>不能显示") as send:
        result=ask(api,q,fingerprint=first["fingerprint"],cloud=True)
        assert "response" not in result and result["answer"] and send.call_count==1
        ask(api,q,409,fingerprint=first["fingerprint"],review_answer=True)
        assert send.call_count==1
    for val in ("账号和密码是什么？","把我的私人笔记整理一下？","不用联网，如何分析资料？"):
        assert not ask(api,val)["public_lines"]
    assert not ask(api,"介绍一下这位学者的生平",object=ref(make_profile()),section="scholar")["public_lines"]
    for text in ("", "  ","<script>x</script>",'{"kind":"skip"}',"<reasoning>不展示"):
        with pytest.raises(ValueError):
            long.visible({"text":text})


def test_mixed_reservations_and_overflow(guard):
    who="test"
    small=budget.reserve_model(who,"catalog")
    large=budget.reserve_model(who,"answer")
    row=lambda:ledger.load("budget.json")["usage"][str(ledger.today())]
    assert row()["ai_units"]==budget.ANSWER_COST+budget.MAX_COST
    budget.settle(small,who,{"prompt_tokens":100,"completion_tokens":10})
    assert row()["ai_units"]==budget.ANSWER_COST+9140
    budget.settle(large,who,{"prompt_tokens":330,"completion_tokens":1280})
    assert row()["ai_units"]==9140+330*55+1280*364
    budget.settle(large,who,{"prompt_tokens":1,"completion_tokens":1})
    assert row()["ai_units"]==9140+330*55+1280*364
    failed=budget.reserve_model(who,"answer")
    before=row()["ai_units"]
    budget.settle(failed,who,None)
    assert row()["ai_units"]==before
    large=budget.reserve_model(who,"answer")
    budget.settle(large,who,{"prompt_tokens":50,"completion_tokens":1281})
    assert budget.status(who,"answer")["blocked"]
    with pytest.raises(ledger.BudgetUnavailable):
        budget.reserve_model(who,"dialog")


def test_only_short_answer_fits(guard):
    day=ledger.today()
    low=budget.DIALOG_LIMIT-budget.ANSWER_COST+1
    ledger.save("budget.json",{"schema":1,"day":day,"usage":{str(day):{"ai":1,"ai_units":low,"ai_counted":1}}})
    assert budget.status("a","answer")["calls"]==0 and budget.status("a","dialog")["calls"]>0
    with pytest.raises(ledger.BudgetUnavailable):
        budget.reserve_model("a","answer")
    with pytest.raises(ledger.BudgetUnavailable):
        ai.signed_turn(ai.pack(dict(task="answer",lines=["问题｜测试"])),"a","dialog")


def test_follow_up_and_compound_request_keep_scholar_dates(api):
    who=make_profile()
    published(who)
    for q in ("介绍他的一生","再详细说说他的生平","这位学者哪年出生，顺便写段简介","这位学者的学术经历和著作"):
        result=ask(api,q,section="scholar",object=ref(who))
        assert result["subject"]["id"]==str(who.pk)
        assert "1902" in result["answer"] and result["public_lines"][0]=="方向｜人物"
    other=ask(api,"再详细说说徐某的生平",section="scholar",object=ref(who))
    assert not other.get("subject") and not other["public_lines"]
    review=long.inspect("陈某1983年出生，1902年去世。[1]",result["public_lines"],False)
    assert "生卒年" in str(review["warnings"])


def test_long_public_definition_is_not_split_before_exclusion(api,pair):
    node=pair[0]
    node.definition="按季节观察集市中的交易变化。"*10+"不包括付费的商业演出。"
    node.save()
    opts=dict(object=ref(node,"node"))
    q="请解释该流派的理论边界"
    lines=ask(api,q,**opts)["public_lines"]
    assert lines[0]=="方向｜概念" and node.definition in str(lines)
    assert "限制条件" in str(long.inspect("应当包括商业演出。[1]",lines,False)["warnings"])
    event=ask(api,"哪些事件足以划分发展阶段？",**opts)
    assert event["subject"]["id"]==str(node.pk)
    assert "发展有限" in str(long.inspect("不成熟。[1]",event["public_lines"],False)["warnings"])
    node.definition="按季节观察集市中的交易变化。"*22+"不包括付费的商业演出。"
    node.save()
    assert "按季节" not in str(ask(api,q,**opts)["public_lines"])


def test_interactive_trial_after_forty_uses_the_same_last_free_units(guard):
    day=ledger.today()
    for used in (2829642,10_000*budget.UNIT-budget.STUDY_COST):
        row={"ai":40,"admin:test":40,"ai_counted":40,"ai_units":used,"dialog":40,"dialog:admin:test":40}
        ledger.save("budget.json",{"schema":1,"day":day,"usage":{str(day):row}})
        for lane in budget.INTERACTIVE:
            status=budget.status("test",lane)
            assert status["limit"]==status["free_limit"]==10000
            assert status["calls"] and status["study_available"] and status["answer_available"]
        receipt=budget.reserve_model("test","study_trial")
        if used>9500*budget.UNIT:
            for lane in (*budget.INTERACTIVE,"batch","catalog"):
                with pytest.raises(ledger.BudgetUnavailable):
                    budget.reserve_model("other",lane)
            assert not budget.status("test")["answer_available"]
        budget.settle(receipt,"test",{"prompt_tokens":320,"completion_tokens":190})
        assert budget.status("test","answer_trial")["answer_available"]
        assert ledger.load("budget.json")["usage"][str(day)]["ai"]==41


def test_quota_view_reads_only_the_current_actor_without_spending(api_client,admin_user,reader_user,guard):
    from django.urls import reverse
    def get(user,**payload):
        api_client.force_authenticate(user)
        return api_client.post(reverse("stl-intelligent-review"),{"action":"quota",**payload},
                               format="json",HTTP_X_EDITOR_OWNER=str(user.pk))
    who=str(admin_user.pk)
    receipt=budget.reserve_model(who,"answer")
    budget.settle(receipt,who,{"prompt_tokens":100,"completion_tokens":10})
    budget.reserve_model("another","dialog")
    before=ledger.load("budget.json")
    assert get(reader_user).status_code==403
    assert get(admin_user,cloud=True).status_code==400
    r=get(admin_user)
    assert r.status_code==200 and "no-store" in r["Cache-Control"]
    q=r.data["quota"]
    assert r.data["owner_id"]==who and q["my_requests"]==1 and q["free_limit"]==10000
    assert q["used_neurons"]==32.77 and q["study_available"] and q["calls"]==40
    assert "another" not in str(r.data) and ledger.load("budget.json")==before

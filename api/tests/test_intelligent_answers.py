"""Synthetic librarian questions. No live provider, production data or OCR."""
from uuid import uuid4
from unittest.mock import patch

import pytest
from django.urls import reverse

from catalog.models import (Person, ScholarProfile, KnowledgeNode, EditorialRevision,
                            TheoryTimelineEvent, TimelineEventRelation, Work, Edition)
from catalog.services import intelligent_answers as answers
from distribution import intelligent_budget
from .test_stl_edge_free import guard

pytestmark = pytest.mark.django_db


@pytest.fixture
def api(api_client, admin_user, guard):
    def run(question, code=200, user=admin_user, owner=None, **fields):
        api_client.force_authenticate(user)
        response = api_client.post(reverse("stl-intelligent-review"),
            {"action":"answer", "section":"scholar", "question":question, **fields}, format="json",
            HTTP_X_EDITOR_OWNER=str(owner or user.pk))
        assert response.status_code==code,(response.status_code,response.data)
        assert "no-store" in response["Cache-Control"]
        return response.data
    return run


def make_profile(name="陈某"):
    p=Person.objects.create(preferred_name=name,authority_status="verified",birth_year=1902,death_year=1983,
                            biography="陈某在江边调查集市。")
    return ScholarProfile.objects.create(person=p,slug=uuid4().hex,editorial_status="published",
                                        short_description="陈某研究季节性集市与村际交往。")


def published(row):
    p=row.person
    EditorialRevision.objects.create(target_type="scholar_profile",target_id=row.pk,status="published",revision=1,
        idempotency_key=uuid4().hex,materialized_preview={"person":{"preferred_name":p.preferred_name,
        "biography":p.biography,"birth_year":p.birth_year,"death_year":p.death_year},
        "short_description":row.short_description})


def ref(row, kind="scholar"):
    return {"kind":kind,"id":str(row.pk)}


@pytest.mark.parametrize("question,term", [
    ("请介绍一下陈某的生平。","陈某"),("马克斯·韦伯的生卒年？","马克斯·韦伯"),
    ("历史制度主义的发展脉络是什么？","历史制度主义"),("他是哪一年出生的？",""),
    ("这位学者的生平简介",""),("这个流派如何发展？",""),("他的代表作呢？",""),
    ("你能告诉我马克斯·韦伯的生卒年吗？","马克斯·韦伯"),
    ("我想了解一下张某的个人简介","张某"),
    ("请给我写一个关于李某的生平简介","李某"),
    ("他这一生有哪些重要经历？",""),("陈某写了哪些书？","陈某"),
    ("这个学派有哪几个发展阶段？",""),("麻烦介绍一下李某的生平。","李某"),
    ("你知道这个学者有哪些代表作吗？",""),
    ("那她呢？",""),("生卒年呢？",""),("什么是历史制度主义","历史制度主义"),
])
def test_subject_boundaries(question,term):
    assert answers.subject(question)==term


def test_dates_local_then_continue_and_switch(api,admin_user):
    a=make_profile()
    b=make_profile("李某")
    with patch.object(answers,"model",side_effect=AssertionError),patch.object(answers.references,"lookup",side_effect=AssertionError):
        data=api("陈某的生卒年？",object=ref(b))
        assert data["subject"]["id"]==str(a.pk)
        assert "1902" in data["answer"] and "1983" in data["answer"]
        assert not data["public_lines"]
        assert a.short_description in api("介绍一下他的生平",object=ref(b),follow=ref(a))["answer"]
        assert api("李某是谁？",object=ref(a),follow=ref(a))["subject"]["id"]==str(b.pk)
        assert api("这个人是谁？",object=ref(b))["subject"]["id"]==str(b.pk)
        assert not api("徐某的生卒年？",object=ref(b))["subject"]
    assert intelligent_budget.status(str(admin_user.pk))["used"]==0


def test_ambiguous_name_no_automatic_lookup(api):
    make_profile()
    make_profile()
    data=api("陈某的生卒年？")
    assert len(data["matches"])==2 and not data["term"] and not data["public_lines"]
    assert "1902" not in data["answer"]
    api("陈某的生卒年？",403,online=True,fingerprint=data["fingerprint"])


def test_private_form_never_leaves_and_conflict_wins(api):
    obj=make_profile()
    published(obj)
    state={"section":"scholar","dirty":True,"total":3,"facts":[{"field":"dates","value":"生于1956，卒于1923"}]}
    page=api("我刚填了什么？",object=ref(obj),frame=state)
    assert "陈某" in page["answer"] and "3 项" in page["answer"] and "出生年晚于" in page["answer"]
    q="他的生平"
    local=api(q,object=ref(obj),frame=state)
    assert not local["public_lines"] and not local["term"]
    api(q,403,object=ref(obj),frame=state,cloud=True,fingerprint=local["fingerprint"])
    api(q,400,object=ref(obj),frame={**state,"section":"topic"})
    api(q,400,object=ref(obj),cloud=True)
    api(q,400,object=ref(obj),selected=[1])
    api(q,400,object=ref(obj),online=True,cloud=True,fingerprint=local["fingerprint"])


def test_permission_and_read_only(api,reader_user):
    a=make_profile()
    api("他是谁？",403,user=reader_user,object=ref(a))
    api("他是谁？",403,owner=reader_user.pk,object=ref(a))
    res=api("帮我直接发布",object=ref(a))
    assert not res["public_lines"] and not res["term"]
    assert not api("只在馆内核对生平",object=ref(a))["public_lines"]


def test_published_bio_only_and_cache(api,monkeypatch,admin_user):
    row=make_profile()
    published(row)
    q="介绍一下他的生平"
    frame={"section":"scholar","dirty":True,"total":0,"facts":[{"field":"description","value":"这个备注没有公开"}]}
    reply=api(q,object=ref(row),frame=frame)
    assert row.short_description in str(reply["public_lines"])
    assert "没有公开" not in str(reply["public_lines"])
    seen=[]
    def turn(url,content,**kw):
        text=content.decode()
        assert "没有公开" not in text and q not in text and str(row.pk) not in text
        assert '"task":"prose"' in text
        seen.append(text)
        result={"kind":"简介","text":row.short_description,"cue":"集市","rows":[3]}
        return answers.ai.httpx.Response(200,request=answers.ai.httpx.Request("POST",url),
            json={"text":answers.json.dumps(result),"usage":{"prompt_tokens":410,"completion_tokens":36}})
    monkeypatch.setattr(answers.ai.httpx,"post",turn)
    for text in [q,"给我讲讲生平"]:
        preview=api(text,object=ref(row),frame=frame)
        result=api(text,object=ref(row),frame=frame,cloud=True,fingerprint=preview["fingerprint"])
        assert result.get("draft")==row.short_description,result
        assert len(result["citations"])==1
    assert len(seen)==1
    row.short_description="这是更新后尚未发布的材料。"
    row.save()
    api(q,409,object=ref(row),frame=frame,cloud=True,fingerprint=reply["fingerprint"])
    assert row.short_description not in str(api(q,object=ref(row))["public_lines"])


def test_missing_dates_and_external_exact_query_only(api):
    row=make_profile()
    row.person.death_year=None
    row.person.save()
    q="他的生卒年？"
    res=api(q,object=ref(row))
    assert "未登记逝世年" in res["answer"]
    with patch.object(answers.references,"lookup",return_value={"links":[{"label":"陈某","identity":{"birthYear":"1902"},
            "text":"1902 年生","url":"https://www.wikidata.org/wiki/Q1"}],"manual_links":[],"notes":[]}) as search:
        pick=api(q,object=ref(row),fingerprint=res["fingerprint"],online=True)
        assert search.call_args.args[:2]==("person","陈某")
        assert "身份待核" in pick["reference"]
        assert row.person.death_year is None
        other=api("只在馆内核对生卒年",object=ref(row))
        api("只在馆内核对生卒年",403,object=ref(row),online=True,fingerprint=other["fingerprint"])
        assert search.call_count==1


def test_history_bound_to_approved_events(api):
    node=KnowledgeNode.objects.create(node_type="theory_tradition",canonical_name_zh="合成流派",
                                      definition="以集市观察交往。",slug="market",status="published")
    args={"object":ref(node,"node"),"section":"node"}
    q="这个流派如何发展？"
    assert "不足" in api(q,**args)["answer"]
    for year,title,status in [(1953,"出版调查报告","approved"),(1948,"开始田野调查","approved"),(1947,"待审事件","suggested")]:
        ev=TheoryTimelineEvent.objects.create(title=title,start_year=year,review_status=status)
        TimelineEventRelation.objects.create(node=node,event=ev)
    res=api(q,**args)
    assert res["answer"].index("1948") < res["answer"].index("1953")
    assert "待审事件" not in str(res)
    assert "1948" in str(res["public_lines"])
    assert "不能证明思想继承" in res["answer"]
    assert "不能仅凭" in api("这个流派影响了谁？",**args)["answer"]


def test_version_specific_and_changed_subject(api):
    book=Work.objects.create(title="书一",document_type="book")
    selected=Edition.objects.create(work=book,version_label="第一版")
    Edition.objects.create(work=book,version_label="第二版")
    args=dict(section="file",object={**ref(book,"work"),"edition_id":str(selected.pk)})
    res=api("介绍一下这本书",**args)
    assert "第一版" in res["answer"] and "第二版" not in res["answer"]
    api("这本书",409,section="file",object={**ref(book,"work"),"edition_id":str(uuid4())})


def test_cloud_fallback_and_source_change(api):
    obj=make_profile()
    published(obj)
    q="他的生平"
    d=api(q,object=ref(obj))
    with patch.object(answers,"model",return_value=({"kind":"skip"},[])):
        fallback=api(q,object=ref(obj),cloud=True,fingerprint=d["fingerprint"])
        assert not fallback.get("draft") and obj.short_description in fallback["answer"]
    def changed(*a):
        obj.person.biography="档案已有新修订"
        obj.person.save()
        return {},[]
    with patch.object(answers,"model",side_effect=changed):
        api(q,409,object=ref(obj),cloud=True,fingerprint=d["fingerprint"])


def test_timeline_reply_can_split_exact_facts_but_not_swap_or_invent():
    from catalog.services.intelligent_review import parse_model

    rows=answers.wire({"label":"合成流派"},[
        {"title":"馆内年表","text":"1948 · 开始田野调查","share":True},
        {"title":"馆内年表","text":"1953 · 出版调查报告","share":True}
    ],"history")
    def reply(text,ids=(1,2,3)):
        return answers.json.dumps(dict(kind="简介",rows=list(ids),cue="1948 · 开始田野调查",text=text))
    text="1948年，开始田野调查。1953年，出版调查报告。"
    assert parse_model("prose",reply(text),rows)["text"]==text
    for altered in ["1948年，出版调查报告。1953年，开始田野调查。","1948年，开始田野调查。1953年，创立调查学派。",
                    "1953年，出版调查报告。1948年，开始田野调查。","1948年，开始田野调查。"]:
        with pytest.raises(ValueError):
            parse_model("prose",reply(altered),rows)
    with pytest.raises(ValueError):
        parse_model("prose",reply(text,[1,2]),rows)
    normal=[{k:v for k,v in r.items() if k!="answer_event"} for r in rows]
    with pytest.raises(ValueError,match="one sourced sentence only"):
        parse_model("prose",reply(text),normal)


def test_summary_must_match_the_role_of_each_year():
    cited=[{"title":"学者简介","text":"陈某研究季节性集市与村际交往。"},
           {"title":"人物档案","text":"陈某1902 年出生，1983 年去世。"}]
    assert answers.supports_summary("陈某1902年出生，1983年去世，研究季节性集市与村际交往。",cited,"bio")
    for text in ["陈某1983年出生，1902年去世。","陈某生于1983年。","陈某1902年创立某学派。","陈某卒于1984年。"]:
        assert not answers.supports_summary(text,cited,"bio")


def test_draft_without_published_revision_never_generates_from_a_new_biography(api):
    row=make_profile()
    q="介绍一下这位学者的生平"
    local=api(q,object=ref(row))
    assert not local["public_lines"]
    api(q,403,object=ref(row),cloud=True,fingerprint=local["fingerprint"])


def test_changed_user_or_source_cannot_accept_cached_request(api):
    row=make_profile()
    published(row)
    q="介绍生平"
    d=api(q,object=ref(row))
    row.person.merged_into=make_profile("陈乙").person
    row.person.authority_status="merged"
    row.person.save()
    with patch.object(answers,"model",side_effect=AssertionError):
        api(q,409,object=ref(row),cloud=True,fingerprint=d["fingerprint"])

def test_saved_dates_and_form_remain_distinguishable(api):
    row=make_profile()
    published(row)
    state={"section":"scholar","tab":"identity","dirty":True,"total":0,
           "facts":[{"field":"dates","value":"生于1904，卒于1983"}]}
    options=dict(object=ref(row),frame=state,form_name="陈某")
    page=api("我刚才填写的生卒年有什么问题？",**options)
    assert page["intent"]=="page"
    assert "基本信息" in page["answer"] and "1904" in page["answer"] and "1902" in page["answer"]
    local=api("请简要介绍一下这位学者的生平",**options)
    assert "表单中是 1904" in local["answer"] and "馆内记为 1902" in local["answer"]
    assert not local["public_lines"] and not local["term"]
    renamed=api("他的生平",**{**options,"form_name":"陈乙"})
    assert "馆内名称不同" in renamed["answer"] and not renamed["public_lines"]


def test_new_profile_sees_local_namesake_and_page_question_overrides_followup(api):
    row=make_profile()
    published(row)
    frame={"section":"scholar","tab":"identity","dirty":True,"total":0,"facts":[]}
    preview=api("生平简介",frame=frame,form_name="陈某")
    assert "同名" in preview["answer"] and row.short_description in preview["answer"]
    assert not preview["term"] and not preview["public_lines"]
    other=make_profile("李某")
    assert api("当前这位学者的生卒年？",object=ref(other),follow=ref(row))["subject"]["label"]=="李某"
    assert "尚未绑定" in api("我现在在哪个页面？",frame=frame,form_name="李某")["answer"]


def test_summary_takes_only_complete_sentences_from_screened_public_material(api):
    row=make_profile()
    row.short_description="陈某考察村庄。"+"长句尚未结束"*60
    row.person.biography="陈某调查集市。"+"其他材料"*60+"私人备注"
    row.save()
    row.person.save()
    published(row)
    preview=api("生平简介",object=ref(row))
    assert "学者简介｜陈某考察村庄。" in preview["public_lines"]
    assert "陈某调查集市" not in str(preview["public_lines"])
    assert "长句" not in str(preview["public_lines"])


@pytest.mark.parametrize("section,field,value,notice", [
    ("work","edition","把第七次印刷填为第七版。","印次"),
    ("scholar","dates","出生于1956年，逝世于1923年。","出生年晚于"),
    ("node","definition","向量相似，未查到引文或其他材料。","相似性只能"),
    ("issue","argument","只见二手转引，原出处不详。","转引来源"),
])
def test_original_trial_risks_detected_locally_regardless_of_position(api,section,field,value,notice):
    fields=[{"field":field,"value":value},{"field":"description","value":"其余说明"}]
    with patch.object(answers,"model",side_effect=AssertionError):
        for order in (fields,fields[::-1]):
            payload=dict(section=section,frame=dict(section=section,dirty=True,total=0,facts=order))
            result=api("我刚填了什么？",**payload)
            assert notice in result["answer"] and not result["public_lines"]
        control=api("我刚填了什么？",section=section,frame=dict(section=section,dirty=True,total=0,facts=fields[1:]))
        assert notice not in control["answer"]

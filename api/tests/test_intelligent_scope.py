"""Curation guardrails. Use synthetic inputs and no network."""
import json
from unittest.mock import patch

import pytest
from django.core.cache import cache

from .test_intelligent_review import book, guard, outline_source, ai, Page, src
from catalog import intelligent_queue as queue
from catalog.services.workspace_edits import workspace_edit_version
from catalog.services.intelligent_review import parse_model

@pytest.mark.django_db
@pytest.mark.parametrize('status,batch', [('private',False),('restricted',False),('registered',False),('registered',True)])
def test_no_prose_in_cloud_payload(book, status, batch):
    asset, _, post, base = book
    asset.access_status = status
    asset.save()
    marker = '本页是一段未公开的合成短文'
    Page.objects.filter(asset=asset, index=1).update(text=marker+'\n河谷出版社\n作者：演示甲')
    cache.clear()
    version = workspace_edit_version(asset.edition)
    with patch.object(src,'lookup_sources') as web, patch.object(ai.httpx,'post') as model:
        if batch:
            response = post(action='start', items=[{'id':base['edition'],'version':version}], online=False, cloud=True)
            queue.tick()
        else:
            response = post(online=False, cloud=True, command='检查书目', version=version)
        assert response.status_code == 200
        assert not web.called
        assert all(marker not in call.kwargs['content'].decode() for call in model.call_args_list), '书目请求夹带了合成正文'


@pytest.mark.django_db
@pytest.mark.parametrize('message',['不联网','不要把这本书发给模型','只在馆内查','请勿联网','仅在书库内检索','不要用云端'])
def test_local_instruction(book, message):
    _, _, post, _ = book
    cache.clear()
    with patch.object(src,'lookup_sources',return_value=([],[])) as web, patch.object(ai.httpx,'post') as model:
        assert post(online=True,cloud=True,command=message).status_code == 200
        assert not (model.called or web.called), '本机要求仍触发了模型或查询'



@pytest.mark.django_db
def test_own_workload_limits_and_manual_open(book,admin_user,superadmin_user):
    from ingestion.models import UploadBatch,UploadItem
    _,_,post,_=book
    batch=UploadBatch.objects.create(created_by=admin_user,expected_count=2)
    for _ in range(2):
        UploadItem.objects.create(batch=batch,source_filename="合成材料.pdf",status="received",sha256="4"*64,
                                  staging_status="uploaded")
    other=UploadBatch.objects.create(created_by=superadmin_user,expected_count=1)
    UploadItem.objects.create(batch=other,source_filename="另一批.pdf",status="failed")
    with patch.object(ai.httpx,"post") as model:
        reply=post(action="workload",cloud=True)
        assert reply.status_code==200,reply.data
        assert reply.data["duplicates"]==1 and len(reply.data["items"])==2
        assert reply.data["items"][0]["label"]=="等待导入"
        assert not post(action="workload",batch=str(other.pk)).data["items"]
        model.assert_not_called()


@pytest.mark.django_db
def test_pin_rechecks_source_and_never_auto_sends(book,admin_user):
    from catalog.models import EvidenceSpan, Topic
    from .v304_helpers import activate_catalog_revision
    asset,_,post,_=book
    page=asset.pages.get(index=1)
    page.text="先列出范围。学者转述了这一主张。但他并不赞成。"
    page.save()
    doc=asset.document_revisions.get()
    text="学者转述了这一主张。"
    start=page.text.index(text)
    EvidenceSpan.objects.create(page=page,document_revision=doc,page_number=1,start_offset=start,
        end_offset=start+len(text),original_text=text,content_hash="6"*64)
    asset.access_status="public"
    asset.save()
    edition=asset.edition
    edition.state="published"
    edition.save()
    activate_catalog_revision(edition,reader_asset=asset,document_revision=doc)
    edition.refresh_from_db()
    params=dict(action="guide",section="curation",task="attribution",command="转述",version=workspace_edit_version(edition))
    with patch.object(ai.httpx,"post") as model:
        preview=post(**params)
        assert preview.status_code==200,preview.data
        pin=next(iter(preview.data["pins"].values()))
        assert text not in str(pin)
        topic=Topic.objects.create(name="学术交流",slug="pin-test",editorial_status="published")
        args=dict(edition=None,action="guide",section="topic",task="taxonomy",object=dict(kind="topic",id=str(topic.pk)),pin=pin)
        reply=post(**args)
        assert reply.status_code==200,reply.data
        ids=[i+1 for i,row in enumerate(reply.data["rows"]) if row["group"]]
        assert len(ids)==3
        assert post(**args,cloud=True,selected=ids,fingerprint=reply.data["fingerprint"]).status_code==400
        from catalog.models import Person,ScholarProfile,KnowledgeNode
        from .test_issue_workbench_20261022 import new_issue
        scholar=ScholarProfile.objects.create(person=Person.objects.create(preferred_name="核对员"),slug="test-pin")
        node=KnowledgeNode.objects.create(canonical_name_zh="学术交流",slug="test-pin",node_type="concept")
        issue=new_issue(admin_user)
        for kind,obj,task in [("scholar",scholar,"attribution"),("node",node,"taxonomy"),("issue",issue,"reading")]:
            other=post(edition=None,action="guide",section=kind,task=task,object=dict(kind=kind,id=str(obj.pk)),pin=pin)
            assert other.status_code==200 and other.data["pins"][pin["passage"]]==pin
        asset.access_status="registered"
        asset.save()
        assert post(**args).status_code==409
        asset.access_status="public"
        asset.save()
        page.text+="补记。"
        page.save()
        assert post(**args).status_code==409
        model.assert_not_called()


@pytest.mark.django_db
def test_stage_and_duplicate_dependency(book):
    from catalog.models import ReadingPath, ReadingPathStage, ReadingPathItem, Work
    asset,_,post,_=book
    path=ReadingPath.objects.create(title="河谷调查",slug="path-check",status="published")
    stage=ReadingPathStage.objects.create(reading_path=path,name="河谷市场")
    work=Work.objects.create(title="河谷集市")
    row=ReadingPathItem.objects.create(reading_path=path,work=work,stage=stage,stage_name=stage.name)
    args=dict(edition=None,action="guide",section="reading_path",task="reading",object=dict(kind="reading_path",id=str(path.pk)),
              refs=[dict(kind="work",id=str(work.pk))])
    assert "已经在路径" in str(post(**args).data)
    row.dependencies=[{"kind":"learning_order","item_id":str(row.pk)}]
    row.save()
    reply=post(**args)
    assert not reply.data["ready"] and "先修" in str(reply.data)


@pytest.mark.parametrize("task,lines,result",[
    ("structure",[("heading","第2页","调查 第三卷"),("heading","第3页","调查 第三卷")],
     dict(kind="篇名",rows=[1,2],cue="调查 第三卷")),
    ("consistency",[("description","简介","本书1982年首次出版。"),("description","说明","本书1992年修订再版。")],
     dict(kind="版本",rows=[1,2],cue="首次出版")),
    ("taxonomy",[("name","作品","林舟通信录"),("candidate","理论流派","河谷学派")],
     dict(kind="相关学科",rows=[1,2],cue="河谷学派")),
    ("prose",[("goal","任务","写导读"),("candidate","候选","河谷调查"),("candidate","候选","水文变迁")],
     dict(kind="导读",rows=[2],cue="河谷调查",text="从河谷调查读到水文变迁。")),
    ("relation",[("name","作品","甲书"),("name","作品","乙书"),("relation","已发布关系","甲书 → 乙书 · 引用")],
     dict(kind="批评",rows=[1,2,3],cue="引用")),
])
def test_reject_unfounded_semantics(task,lines,result):
    rows=[dict(role=k,title=t,text=v) for k,t,v in lines]
    with pytest.raises(ValueError):
        parse_model(task,json.dumps(result),rows)


def test_wire_order_returns_original_proof_ids(guard):
    rows=[dict(role=k,title=t,text=v,value=t+"｜"+v) for k,t,v in
          [("goal","任务","用题名介绍范围"),("candidate","候选","河流改道与村落迁移"),("candidate","候选","沿河聚落的历史变迁")]]
    with patch.object(ai.httpx,"post") as net:
        net.return_value.json.return_value={"text":json.dumps({"kind":"简介","rows":[1,2],
            "cue":"候选｜河流改道与村落迁移","text":"本期阅读范围包括河流改道与村落迁移、沿河聚落的历史变迁。"})}
        result=ai.ask(rows,"test","prose","curation")
    assert result["rows"]==[2,3] and result["cue"]==rows[1]["text"]
    assert json.loads(net.call_args.kwargs["content"])["lines"][-1]==rows[0]["value"]



@pytest.mark.django_db
def test_filtered_upload_causes_and_page_reset(book,admin_user):
    from ingestion.models import UploadBatch,UploadItem
    _,_,post,_=book
    batch=UploadBatch.objects.create(created_by=admin_user,expected_count=3)
    for n,reason in enumerate(["one","two","one"]):
        UploadItem.objects.create(batch=batch,source_filename=f"{n}.pdf",status="failed",staging_error_code=reason)
    reply=post(action="workload",group_index=0,offset=30)
    assert reply.data["offset"]==0 and reply.data["causes"]==[{"code":"one","total":2},{"code":"two","total":1}]
    assert len(post(action="workload",cause="one").data["items"])==2


@pytest.mark.django_db
def test_placement_only_activated_titles_and_no_invented_candidates(book):
    from catalog.models import Topic
    from .v304_helpers import activate_catalog_revision
    asset,_,post,_=book
    topic=Topic.objects.create(name="测试内容",slug="position",editorial_status="published")
    edition=asset.edition
    args=dict(edition=None,action="guide",section="materials",task="reading",placement=str(topic.pk),placement_kind="topic",
              refs=[dict(kind="work",id=str(edition.work_id),edition_id=str(edition.pk))])
    reply=post(**args)
    assert reply.status_code==200,reply.data
    assert not any(r["role"]=="candidate" for r in reply.data["rows"])
    assert post(**args,hints=[dict(kind="candidate",value="未经核对的作品")]).status_code==400
    edition.state="published"
    edition.save()
    activate_catalog_revision(edition,reader_asset=asset,document_revision=asset.document_revisions.get())
    edition.refresh_from_db()
    title=edition.active_catalog_revision.snapshot["work"]["title"]
    edition.work.title="私下新改的书名"
    edition.work.save()
    reply=post(**args)
    assert reply.status_code==200 and any(title in r["text"] for r in reply.data["rows"])
    assert edition.work.title not in str(reply.data)


@pytest.mark.django_db
def test_release_receipt_does_not_treat_index_failure_as_rollback(book):
    from catalog.models import KnowledgePublicationEvent
    from .v304_helpers import activate_catalog_revision
    asset,_,post,_=book
    edition=asset.edition
    edition.state="published"
    edition.save()
    activate_catalog_revision(edition,reader_asset=asset,document_revision=asset.document_revisions.get())
    edition.refresh_from_db()
    KnowledgePublicationEvent.objects.create(event_type="catalog_updated",object_type="edition",object_id=edition.pk,
        catalog_revision=edition.active_catalog_revision,status="failed",idempotency_key="synthetic-event")
    with patch.object(ai.httpx,"post") as network:
        result=post(action="guide",section="publication",task="consistency",version=workspace_edit_version(edition))
    assert result.status_code==200,result.data
    local=[r["text"] for r in result.data["rows"] if not r["allowed"]]
    assert any("已生效" in line for line in local) and any("后续处理失败" in line for line in local)
    network.assert_not_called()


def test_automatic_book_rows_reject_unlabelled_prose_even_on_imprint_page():
    rows=[{"page":1,"value":v} for v in ["这是一段很短的说明","文中提到作者的经历","合成出版社","书名：集市研究"]]
    assert src.catalog_model_rows(rows)==rows[2:]


@pytest.mark.django_db
def test_guide_retains_local_only_command_and_denies_changed_consent(book):
    _,_,post,_=book
    args=dict(action="guide",section="contributors",task="identity",
              hints=[dict(kind="role",value="甲 译"),dict(kind="role",value="乙 著")])
    with patch.object(ai.httpx,"post") as network:
        public=post(**args).data
        local=post(**args,instruction="核对署名，请勿把材料外发")
        assert not local.data["ready"]
        assert not any(row["allowed"] for row in local.data["rows"])
        assert post(**args,instruction="拒绝外发",cloud=True,selected=[1,2],fingerprint=public["fingerprint"]).status_code==409
        network.assert_not_called()


@pytest.mark.django_db
def test_intake_carries_translator_to_contributors_locally(book,admin_user):
    from ingestion.models import UploadItem,UploadBatch
    from ingestion.intake_confirmation import version,edition_version
    asset,_,post,_=book
    batch=UploadBatch.objects.create(created_by=admin_user,expected_count=1)
    item=UploadItem.objects.create(batch=batch,source_filename="synthetic.pdf",status="ready",
                recognized_metadata={"title":asset.edition.work.title,"translators":["译者丙"],"version_label":"重印"})
    with patch.object(ai.httpx,"post") as network:
        result=post(action="guide",section="intake",task="edition",intake=str(item.pk),edition=None,version=version(item),
                    other=str(asset.edition_id),other_version=edition_version(asset.edition))
        assert any(r["text"]=="译者丙" for r in result.data["rows"])
        item.edition=asset.edition
        item.save()
        changes=post(action="guide",section="contributors",task="identity",version=workspace_edit_version(asset.edition))
        assert any(not r["allowed"] and r["text"]=="译者丙" and str(item.pk) in r["url"] for r in changes.data["rows"])
        network.assert_not_called()


@pytest.mark.django_db
def test_bibliography_keeps_publication_preflight_without_document(book):
    from catalog.models import Edition,Work
    from ingestion.services.publication import publication_preflight
    _,_,post,_=book
    work=Work.objects.create(title="河谷研究",document_type="journal_article")
    edition=Edition.objects.create(work=work,publication_mode="bibliographic",journal_title="研究季刊",publication_year=2020)
    result=post(action="guide",section="publication",task="consistency",edition=str(edition.pk),version=workspace_edit_version(edition))
    assert result.status_code==200,result.data
    assert any("只有书目" in note for note in result.data["notes"])
    assert [n for n in result.data["notes"] if n.startswith("上架前要处理")] == [
        "上架前要处理："+s for s in publication_preflight(edition)["blockers"]]
    assert not edition.assets.exists()


@pytest.mark.django_db
def test_private_article_analysis_remains_blocked_without_source(book,admin_user):
    from uuid import uuid4
    from .test_issue_workbench_20261022 import new_issue
    from catalog.services import editorial_issues
    _,_,post,_=book
    from rest_framework.exceptions import ValidationError
    block={"id":str(uuid4()),"type":"analysis","style":"paragraph","text":"本段私稿尚无依据"}
    with pytest.raises(ValidationError,match="真实来源"):
        new_issue(admin_user,body_blocks=[block])
    # Current saves already reject this. Exercise the review of older or imported drafts.
    issue=new_issue(admin_user)
    before=editorial_issues.edit_version("recommendation_issue",issue.pk)
    draft={**editorial_issues.issue_draft_payload(issue),"body_blocks":[block]}
    with patch.object(editorial_issues,"issue_draft_payload",return_value=draft):
        reply=post(action="guide",section="issue",task="consistency",edition=None,object={"kind":"issue","id":str(issue.pk)})
    assert reply.status_code==200,reply.data
    assert any(r["title"]=="请先处理" and "来源" in r["text"] for r in reply.data["rows"])
    assert all(not r["allowed"] for r in reply.data["rows"])
    assert before==editorial_issues.edit_version("recommendation_issue",issue.pk)


@pytest.mark.django_db
def test_timeline_preserves_actual_precision_and_local_draft(book):
    from catalog.models import TheoryTimelineEvent
    _,_,post,_=book
    event=TheoryTimelineEvent.objects.create(title="合成事件",date_label="约1930年",start_year=1930,source="合成出处")
    response=post(action="guide",section="timeline",task="relation",edition=None,event=str(event.pk),
                  hints=[{"kind":"year","value":"1931年"}])
    assert response.status_code==200,response.data
    assert any("1931" in note and "约1930" in note for note in response.data["notes"])
    assert not any(r["allowed"] for r in response.data["rows"])

@pytest.mark.parametrize("draft,gap",[
    ("两种市场的交易规则有何不同？","repeated"),
    ("常设市场的交易规则在哪些方面有所不同？","one_sided"),
])
def test_glm_reading_does_not_offer_a_repeated_or_one_sided_question(draft,gap):
    rows=[dict(role=k,text=v) for k,v in [
        ("candidate","定期集市的交易规则"),("candidate","常设市场的交易规则"),
        ("goal","为两项材料拟一个对读问题"),("goal","两种市场的交易规则有何不同？")]]
    raw=dict(kind="对读",rows=[1,2],cue=rows[0]["text"],text=draft)
    result=parse_model("reading",json.dumps(raw),rows)
    assert result["question_gap"]==gap and result["rows"]==[1,2]
    assert "text" not in result
    with pytest.raises(ValueError):
        parse_model("reading",json.dumps({**raw,"rows":[1,3]}),rows)

def test_public_comparison_titles_and_topics():
    rows = [dict(role="candidate",text=s) for s in ("规训与惩罚", "江村经济", "乡土中国")]
    rows.append(dict(role="goal",title="问题",text="江村经济和乡土中国各用什么材料观察乡村？"))
    raw = dict(kind="对读", rows=[2,3], cue="江村经济", text="材料来源")
    result = parse_model("reading", json.dumps(raw), rows)
    assert result["lens"]=="材料来源" and result["rows"]==[2,3]
    assert all(r["text"] in result["text"] for r in rows[1:3]) and "规训" not in result["text"]
    for bad in [dict(rows=[2,1]),dict(rows=[2,2]),dict(rows=[2,4]),dict(cue="乡土中国"),
                dict(text="两位作者的分歧"),dict(rows=[2,3,4])]:
        with pytest.raises(ValueError):
            parse_model("reading",json.dumps({**raw,**bad}),rows)
    rows[1]["text"], rows[2]["text"] = "有机化学实验器材目录", "三角函数速查表"
    with pytest.raises(ValueError):
        parse_model("reading",json.dumps({**raw,"cue":rows[1]["text"]}),rows)


def test_no_school_from_topic_match():
    rows=[dict(role="description",text="本书通过家庭访谈研究邻里互助。"),dict(role="candidate",title="主题",text="邻里互助")]
    raw=dict(kind="相关学科",rows=[1,2],cue="邻里互助")
    with pytest.raises(ValueError):
        parse_model("taxonomy",json.dumps(raw),rows)
    assert parse_model("taxonomy",json.dumps({**raw,"kind":"研究主题"}),rows)["kind"]=="研究主题"


def test_topic_unsaved_preview_accepts_only_attached_notes():
    from catalog.backoffice_views import TopicPreviewRequestSerializer
    from uuid import uuid4
    key=str(uuid4())
    for selection, notes, valid in [([key],{key:" 保留此项 "},True),([],{key:"错误项"},False),
                                    ([key],{key:"多"*601},False),([key],{key:5},False),([],{},True)]:
        form=TopicPreviewRequestSerializer(data={"curation":{"edition_ids":selection,"association_notes":{"edition_ids":notes}}})
        assert form.is_valid()==valid,form.errors
        if valid and selection:
            assert form.validated_data["curation"]["association_notes"]["edition_ids"]=={key:"保留此项"}


@pytest.mark.django_db
def test_public_references_never_submit_editor_or_call_glm(book,admin_user,reader_user):
    from catalog.services import intelligent_references as refs
    from django.urls import reverse
    _,client,_,_=book
    args=dict(action="references",online=True,command="社会分层",reference_kind="subject")
    def send(**over):
        return client.post(reverse("stl-intelligent-review"),{**args,**over},format="json",HTTP_X_EDITOR_OWNER=str(admin_user.pk))
    cache.clear()
    good={"title":["社会分层的变化"],"type":"journal-article","published":{"date-parts":[[2018]]},
          "DOI":"10.1000/ab", "author":[{"family":"示范"}],"container-title":["合成期刊"]}
    with patch.object(refs,"_read") as web,patch.object(ai.httpx,"post") as cloud:
        for override in [dict(online=False),dict(cloud=True),dict(values={"title":"不应发出"}),
                         *[dict(command=s) for s in ("只查馆内社会分层","测试@邮箱","内部草稿","https://example.org","电话13812345678","《》")]]:
            assert send(**override).status_code==400
        web.assert_not_called()
        web.return_value={"message":{"items":[{**good,"title":["分层教学"]},{**good,"update-to":[{}]},
                                    {**good,"title":["社会分层撤稿"]},{**good,"DOI":"https://invalid"},good,good]}}
        first=send()
        assert first.status_code==200 and len(first.data["links"])==1,first.data
        assert first.data["links"][0]["url"]=="https://doi.org/10.1000/ab"
        assert len(first.data["manual_links"])==2
        assert send().data==first.data
        assert web.call_count==1 and web.call_args.kwargs["query.title"]=="社会分层"
        client.force_authenticate(reader_user)
        assert client.post(reverse("stl-intelligent-review"),args,format="json",HTTP_X_EDITOR_OWNER=str(reader_user.pk)).status_code==403
        cloud.assert_not_called()


@pytest.mark.django_db
def test_author_homonyms_and_unavailable_source(book,admin_user):
    from catalog.services import intelligent_references as refs
    from catalog.models import ScholarProfile, Person
    cache.clear()
    person=Person.objects.create(preferred_name="合成甲",birth_year=1923)
    profile=ScholarProfile.objects.create(person=person,slug="one-author")
    args=dict(edition=None,section="scholar",action="guide",task="identity",object=dict(kind="scholar",id=str(profile.pk)))
    _,_,post,_=book
    assert not any("不止一位" in note for note in post(**args).data["notes"])
    Person.objects.create(preferred_name="合成甲",birth_year=1970)
    assert any("不止一位" in note for note in post(**args).data["notes"])
    with patch.object(refs,"_read") as web:
        web.side_effect=[{"search":[{"label":name,"id":key} for name,key in [("合成甲","Q2"),("合成甲纪念馆","Q3"),("合成甲","Q4")]]},
            {"entities":{"Q2":{"claims":{"P31":[{"mainsnak":{"datavalue":{"value":{"id":"Q5"}}}}]}},"Q4":{"claims":{}}}}]
        result=refs.lookup("person","合成甲",admin_user)
        assert len(result["links"])==1 and web.call_args.kwargs["ids"]=="Q2|Q4"
        web.side_effect=ValueError()
        assert "无法访问" in refs.lookup("person","合成丙",admin_user)["notes"][0]
        refs.lookup("person","合成丙",admin_user)
        assert web.call_count==3


@pytest.mark.django_db
def test_unpublished_comparison_kept_local(book):
    from catalog.models import Work
    asset,_,post,_=book
    second=Work.objects.create(title="未公开材料",document_type="book")
    with patch.object(ai.httpx,"post") as cloud:
        reply=post(action="materials",cloud=True,refs=[dict(kind="work",id=str(i)) for i in (asset.edition.work_id,second.pk)])
        assert reply.status_code==200 and not reply.data["draft"]
        cloud.assert_not_called()


@pytest.mark.parametrize("question,warn", [
    ("江村经济和乡土中国各用什么材料观察乡村？", False),
    ("", False),
    ("两种市场的交易规则有何不同？", True),
])
def test_comparison_instruction_is_not_a_reading_goal(question, warn):
    from catalog.services.intelligent_guide import Sources
    from catalog.services.intelligent_context import finish
    sources = Sources()
    sources.add("goal", "任务", "为两项材料拟一个对读问题")
    if question:
        sources.add("goal", "问题", question)
    for title in ("江村经济", "乡土中国"):
        sources.add("candidate", "候选", title)
    finish(sources, {"task": "reading"})
    assert any("题名没有" in note for note in sources.notes) == warn


@pytest.mark.parametrize("error,message", [(ValueError(), "没通过核对"), (TimeoutError(), "暂不可用")])
def test_rejected_reply_and_transport_failure_have_distinct_messages(error, message):
    from types import SimpleNamespace
    from catalog.services.intelligent_review import model
    notes = []
    with patch.object(ai, "configured", return_value=True), patch.object(ai, "analyze", side_effect=error):
        result, _ = model("reading", [{"value":"候选｜江村经济"}, {"value":"候选｜乡土中国"}],
                          SimpleNamespace(pk=1), "sample", notes, False)
    assert not result and len(notes) == 1 and message in notes[0]


def test_comparison_concept_is_a_question_and_no_duplicate_editions():
    rows=[dict(role="candidate",text=title) for title in ("自杀论","社会分工论")]
    rows.append(dict(role="goal",title="问题",text="如何比较社会分工论和自杀论中的社会整合概念？"))
    raw=dict(kind="对读",rows=[1,2],cue="自杀论",text="概念用法")
    result=parse_model("reading",json.dumps(raw),rows)
    assert "是否都用到“社会整合”" in result["text"]
    rows[1]["text"]="自杀论 · 甲出版社"
    with pytest.raises(ValueError):
        parse_model("reading",json.dumps(raw),rows)


@pytest.mark.django_db
def test_supplied_public_references_excluded_from_model(book):
    from catalog.services import intelligent_review as review
    _,_,post,_=book
    ref=dict(kind="Crossref",label="外部检索词不可进入模型",text="待核材料",external=True)
    result=dict(links=[ref],notes=[])
    with patch("catalog.services.intelligent_references.lookup",return_value=result), patch.object(review,"model") as call:
        call.return_value=({},[])
        response=post(edition=None,kind="topic",values={"title":"合成目录"},command="",online=True,cloud=True)
        assert response.status_code==200 and ref in response.data["links"]
        assert call.called
        assert all("外部检索词不可进入模型" not in str(c.args[1]) for c in call.call_args_list)

@pytest.mark.django_db
def test_discovered_titles_must_match_an_active_snapshot(book):
    from catalog.models import Edition
    from catalog.services import intelligent_review as review
    from .v304_helpers import activate_catalog_revision
    import uuid
    asset, _, post, _ = book
    work = asset.edition.work
    query = dict(edition=None, kind="topic", values={"title":"合成目录"}, cloud=True)
    def check(expected):
        with patch.object(review, "model", return_value=({}, [])) as call:
            r = post(**query)
            assert r.status_code == 200 and any(l["label"] == work.title for l in r.data["links"])
            assert [o["value"] for o in call.call_args.args[1]] == ["合成目录"] + expected
        r = post(edition=None, section="materials", task="reading", action="guide", command="合成目录")
        assert r.status_code == 200
        row = next(o for o in r.data["rows"] if o["role"]=="candidate" and o["text"]==work.title)
        assert row["allowed"] == bool(expected)
    check([])
    activate_catalog_revision(Edition.objects.create(work=work, state="published",
        publication_mode="bibliographic", public_slug=uuid.uuid4().hex), fulltext_ready=False)
    check([work.title])
    work.title = "合成目录重新拟题"
    work.save()
    check([])


def test_person_facts_only_for_one_exact_human_with_consistent_dates():
    from catalog.services import intelligent_references as refs
    def claim(**facts):
        return {"mainsnak":{"datavalue":{"value":facts}}}
    def year(n):
        return claim(time=f"+{n}-00-00T00:00:00Z",precision=9)
    claims = {"P31":[claim(id="Q5")],"P569":[year(1910)],"P570":[year(2005)]}
    who = {"claims":claims,"labels":{"en":{"value":"Fei Xiaotong"}}}
    def hits(count=1):
        ids = [f"Q{i+1}" for i in range(count)]
        with patch.object(refs,"_read",side_effect=[
                {"search":[dict(id=i,label="费孝通") for i in ids]}, {"entities":dict.fromkeys(ids,who)}]):
            return refs._person("费孝通")
    assert hits()[0]["identity"] == {"birthYear":"1910","deathYear":"2005","originalName":"Fei Xiaotong"}
    assert all("identity" not in r for r in hits(2))
    claims["P569"].append(year(1911))
    assert "identity" not in hits()[0]
    claims["P569"] = [year(2012)]
    assert "identity" not in hits()[0]


def test_comparison_rejects_duplicate_editions_and_unrelated_free_text():
    for left, right in [("乡土中国 · 甲版","乡土中国 · 乙版"),("代数导论","乡土中国")]:
        rows = [dict(role="candidate",text=t) for t in (left,right)]
        obj = dict(kind="对读",rows=[1,2],cue=left,text=f"《{left}》与《{right}》如何比较？")
        with pytest.raises(ValueError):
            parse_model("reading",json.dumps(obj),rows)

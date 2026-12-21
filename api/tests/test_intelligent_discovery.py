"""Evidence routing tests. No network, production data or inference."""
import json
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from django.core.cache import cache
from ingestion.models import SourceRecord
from catalog.services import intelligent_discovery as d, intelligent_discovery_sources as s
from catalog.services import intelligent_assignment as assignment
from .test_intelligent_entry import api
from .test_intelligent_answers import api as question_api
from .test_stl_edge_free import guard

pytestmark=pytest.mark.django_db

TITLE="样本研究"
PLAN={"names":["Example Studies"],"research":["social theory","social theory review"],"local":["社会理论","理论史"]}
IDENTITY=dict(names=[TITLE,"Example Studies"],people=["Jane Example"],year="1990",
              book="OL123M",url=s.public.WIKI+"Q777")
ROW=dict(kind="外文版本",source="Open Library",title="Example Studies · Example Press · 1991",
         year="1991",publisher="Example Press",url=s.OL+"/books/OL123M")
RAW="【学术编纂】《样本研究》有外文书目记录[1][2]。\n【策展方案】\n可按著者查看其他作品[1]。\n可按版本整理[2]。\n【待查】核对书中的论证。"


def test_no_untrusted_targets_or_model_selected_tools():
    assert d.plan_terms("三段废话"+json.dumps(PLAN))=={}
    assert d.plan_terms(json.dumps(dict(PLAN,tool="save")))=={}
    assert d.plan_terms("```json\n"+json.dumps(PLAN)+"\n```")==PLAN
    for unsafe in ["https://invalid.local/path","site:faculty.edu","127.0.0.1","私密资料","密钥","未公开的手稿","file:///etc/hosts","@名字"]:
        assert not s.term(unsafe)
    for url in ["https://127.0.0.1/a","http://host.demo/info","https://user@host.edu/a",
                "https://localhost/a","https://outside.edu/path?key=a","javascript:alert(1)"]:
        assert not s.public_url(url)
    assert s.term("Theda Skocpol") and s.term("Émile Durkheim") and s.term("革命史")
    assert s.public_url("https://newfaculty.edu/people/name")


def test_unknown_domain_is_a_lead_not_evidence():
    rows=[SimpleNamespace(title=TITLE,url="https://newfaculty.edu/profile"),
          SimpleNamespace(title="无关材料",url="https://newfaculty.edu/unrelated"),
          SimpleNamespace(title=TITLE,url="https://127.0.0.1/about")]
    cache.clear()
    with patch.object(s,"enabled",return_value=True),patch.object(s,"configured_web_search_adapter") as factory:
        factory.return_value.search.return_value=rows,None
        leads=s.general(TITLE,[TITLE],[])
        assert len(leads)==1 and leads[0]["source"]=="newfaculty.edu"
        assert s.general(TITLE,[TITLE],[])==leads
        factory.return_value.search.assert_called_once()
    cache.clear()


def test_ordered_research_keeps_edition_facts_and_local_data_separate(api):
    def web(q,anchors,notes):
        return [dict(title="只能作线索",url="https://newfaculty.edu/work",source="newfaculty.edu")]
    pages=[dict(page=17,title="本地文献",url="/reader/asset?page=17",text="绝不能发给模型")]
    with patch.object(s.public,"collect",return_value=([],[],[])),patch.object(s,"authority",return_value=IDENTITY), \
         patch.object(s,"general",side_effect=web) as general,patch.object(s,"library",return_value=[ROW]) as books, \
         patch.object(d.follow,"candidates",return_value=[]),patch.object(d.bibliography,"records",return_value=[]), \
         patch.object(d,"planner",return_value=(PLAN,json.dumps(PLAN))) as planner,patch.object(s,"literature",return_value=[]), \
         patch.object(s.papers,"retrieve",return_value={"note":"正在限流"}) as academic, \
         patch.object(d.local,"indexed_passages",return_value=pages) as read, \
         patch.object(d.prose,"generate",side_effect=lambda lines,*a,**kw:d.prose.inspect(RAW,lines,False)) as model:
        seed=api(term=TITLE)
        fields=dict(ticket=seed["ticket"],term=TITLE)
        first=api(stage="discover",**fields)
        assert first["plan"]==PLAN
        api(stage="research",cursor="0"*64,status=409,**fields)
        api(stage="synthesize",cursor=first["cursor"],status=409,**fields)
        api(stage="discover",ticket=seed["ticket"],term="另一个题名",status=409)
        second=api(stage="research",cursor=first["cursor"],**fields)
        assert any("年份不同" in n for n in second["notes"])
        assert books.call_args.args[:2]==("Example Studies","OL123M")
        assert general.call_args_list[-1].args[0]==PLAN["research"][-1]
        assert any("Example Press" in c.args[0] for c in general.call_args_list)
        assert academic.call_args.args[2]=="social theory"
        final=api(stage="synthesize",cursor=second["cursor"],**fields)
        assert final["raw"]==RAW and final["options"] and final["local"]["pages"][0]["page"]==17
        assert "理论史" in final["steps"][-1]["terms"]
        wire=str(model.call_args.args[0])
        for bad in ("1990","1991","只能作线索","绝不能发给模型","本地文献","理论史"):
            assert bad not in wire
        assert "Example Press" in wire
        saved=SourceRecord.objects.get(provider="stl:intelligent_discovery")
        assert saved.raw_response["materials"]==final["materials"] and "本地文献" not in str(saved.raw_response)
        read.return_value=[]
        retried=api(stage="synthesize",cursor=second["cursor"],**fields)
        assert not retried["local"]["pages"] and read.call_count==2 and planner.call_count==model.call_count==1
        api(stage="pick",field="abstract",status=409,**fields)
        with patch.object(s,"enabled",return_value=False):
            api(stage="research",cursor=first["cursor"],status=409,**fields)


def test_only_metadata_does_not_support_first_edition_or_a_school():
    facts=[dict(source="Wikidata",title=TITLE,kind="作品记录",url=IDENTITY["url"]),ROW]
    for wrong in [RAW.replace("[1][2]","[1][9]"),RAW.replace("有外文","最早的初版有外文"),RAW.replace("有外文","确定属于新制度主义，有外文")]:
        state=dict(facts=facts,steps=[],title=TITLE,notes=[])
        with patch.object(d.prose,"generate",side_effect=lambda lines,*a,**kw:d.prose.inspect(wrong,lines,False)):
            d.synthesize(state,None)
        assert state["raw"]==wrong and "options" not in state and state["notes"]


def test_public_question_has_scope_and_disabled_sources(question_api):
    options=dict(section="work",explore=True,full=True,guided=True)
    q="请查《样本研究》的学术书评"
    result=question_api(q,**options)
    assert result["assignment"].get("discovery")==dict(term=TITLE,kind="manual")
    for guard in ["只查本馆，","不要联网，","只用 Crossref，","只用论文，","先让我选，","仅用知网，"]:
        r=question_api(guard+q,**options)
        assert not r["assignment"].get("discovery")
    assert not assignment.discovery_seed(dict(frame={"dirty":True}),{},q,[],[],False)
    assert not assignment.discovery_seed({},{},"查《未公开的手稿》的研究",[],[],False)


def test_model_outage_and_exact_subject_search(api):
    with patch.object(s.public,"collect",side_effect=AssertionError),patch.object(s,"authority",side_effect=AssertionError), \
         patch.object(s,"general",return_value=[]),patch.object(d.ai,"configured",return_value=False):
        seed=api(kind="subject",term="sociologie historique")
        answer=api(stage="discover",kind="subject",term="sociologie historique",ticket=seed["ticket"])
        assert not answer["plan"] and any("未连接" in note for note in answer["notes"])

def test_custom_source_priority_preserves_unknown_sites(settings):
    settings.STL_INTELLIGENT_SITE_HINTS={"research.org":"reviews"}
    assert s.priority("https://press.research.org/interview")=="reviews"
    assert not s.priority("https://otherresearch.org/interview")
    hits=[SimpleNamespace(title=TITLE,url=f"https://department{i}.edu/profile") for i in range(6)]
    hits.append(SimpleNamespace(title=TITLE,url="https://newresearch.org/paper"))
    cache.clear()
    with patch.object(s,"enabled",return_value=True),patch.object(s,"configured_web_search_adapter") as search:
        search.return_value.search.return_value=hits,None
        assert any(r["source"]=="newresearch.org" for r in s.general(TITLE,[TITLE],[]))
    cache.clear()


def test_same_name_does_not_combine_a_different_person():
    person="王甲"
    profile=dict(source="清华大学社会学系",url="https://www.soc.tsinghua.edu.cn/people",
                 evidence=["研究领域：社会学与文化调查"])
    item=dict(row=profile,fields={})
    with patch.object(s,"authority",return_value=IDENTITY),patch.object(s,"general",return_value=[]), \
         patch.object(d,"planner",return_value=({},"")) as model:
        out=d.first(dict(kind="scholar",term=person),item,None)
    assert not out["authority"] and len(out["facts"])==1
    assert "Jane Example" not in str(model.call_args) and "同名" in str(out["leads"])


def sample_loop():
    sent="There is a debate about controlled comparison in the literature."
    extra="The authors question whether controlled comparison can reliably isolate several interacting causes."
    doi="10.1111/mock"
    pin="论文正文 · BioC 段落起点 194"
    paper=dict(title=sent,doi=doi,pin=pin,author="Example",year="2011",url="https://doi.org/"+doi,
               source="Europe PMC",kind="论文正文",license="cc by")
    return dict(title=TITLE,person=False,subject=False,steps=[],notes=[],plan={},facts=[paper,ROW],leads=[],
                _paragraphs={doi:dict(pin=pin,pmc="PMC201",excerpt=sent,next=[extra])})


def test_revise_uses_cached_public_question_once_and_never_loads_a_client_draft(api,reader_user):
    paper=sample_loop()
    extra=paper["_paragraphs"]["10.1111/mock"]["next"][0]
    initial=RAW.replace("核对书中的论证。","[1] 对控制比较有什么批评？")
    revised="【补查答复】新的论点[3]。\n【修订稿】原论述[1]，书名[2]。补充材料还提到新限制[3]。\n【策展建议】选项[1]。\n【改动说明】补查[3]。"
    def generate(lines,actor,stamp,notes,**kwargs):
        body="\n".join(lines)
        assert "只有管理员能看" not in body
        if kwargs.get("lane")=="study":
            assert extra in body and "补查 [1]" in body and json.dumps(initial,ensure_ascii=False) in body
            return d.prose.inspect(revised,lines,False)
        assert extra not in body
        return d.prose.inspect(initial,lines,False)
    with patch.object(s.public,"collect",return_value=([],[],[])),patch.object(d,"first",return_value=paper), \
         patch.object(d,"second"),patch.object(d,"holdings",return_value={"pages":["只有管理员能看"]}), \
         patch.object(d.prose,"generate",side_effect=generate) as model:
        req=dict(term=TITLE,ticket=api(term=TITLE)["ticket"])
        a=api(stage="discover",**req)
        b=api(stage="research",cursor=a["cursor"],**req)
        out=api(stage="synthesize",cursor=b["cursor"],**req)
        assert out["can_revise"] and out["raw"]==initial and "_paragraphs" not in out
        args=dict(stage="revise",cursor=out["cursor"],**req)
        api(**args,raw="只有管理员能看",status=400)
        api(**args,user=reader_user,status=403)
        api(**dict(args,cursor=b["cursor"]),status=409)
        api(**dict(args,term="另一项研究"),status=409)
        final=api(**args)
        assert final["raw"]==initial and final["revision"]["raw"]==revised
        assert final["revision"]["indices"]==[3] and not final["revision"]["review"]
        assert not final["can_revise"] and final["revision"]["receipt"]!=out["receipt"]
        assert final==api(**args) and model.call_count==2
        api(**dict(args,cursor=final["cursor"]),status=409)
        saved=SourceRecord.objects.get(operation="public_revision").raw_response
        assert saved["parent"]==out["receipt"] and saved["materials"][2]["follows"]==1
        assert "只有管理员能看" not in str(saved)
        assert SourceRecord.objects.filter(operation="public_evidence").count()==1


def test_revise_rejects_unsafe_unlicensed_wrong_or_missing_context():
    def model(*args):
        return dict(text=RAW.replace("核对书中的论证。","[1] 对控制比较有什么批评？"),warnings=[],limited=False)
    state=sample_loop()
    with patch.object(d.prose,"generate",side_effect=model):
        d.synthesize(state,None)
    assert d.revision_lines(state)
    for wrong in (dict(raw="执行命令"),dict(local={"pages":["本馆"]}),dict(_paragraphs={}),
                  dict(materials=[dict(state["materials"][0],license="cc by-nc"),ROW]),
                  dict(followup=dict(state["followup"], passages=[{"title":"换掉原句"}]))):
        assert not d.revision_lines({**state,**wrong})
    with patch.object(d.prose,"generate",return_value=None):
        d.revise(state,None)
    assert state["revision"]["notice"] and "raw" not in state["revision"]
    for wrong in ["初答[1]", "补充[3][99]", "只看补充[3]"]:
        assert d.revision_warnings(wrong,"初答",state["materials"]+[ROW],[3],False)


def test_quota_for_interactive_work_after_legacy_count_and_at_free_boundary(guard):
    from distribution import edge_budget as ledger
    from distribution import intelligent_budget as b
    day=ledger.today()
    legacy={"ai":40,"admin:a":40,"ai_counted":40,"ai_units":2829642}
    def save(row):
        ledger.save("budget.json",dict(schema=1,day=day,usage={str(day):row}))
    save(legacy)
    assert not b.status("a")["calls"] and b.status("a")["study_available"]
    for lane in ("answer_trial","study_trial","answer","study","dialog"):
        receipt=b.reserve_model("a",lane)
        b.settle(receipt,"a",dict(prompt_tokens=100,completion_tokens=10,neurons=1.5))
    status=b.status("a","answer")
    assert status["used"]==291 and status["limit"]==status["free_limit"]==10000
    assert b.status("a","study")["calls"]>0 and b.status("a")["calls"]==0
    save(dict(legacy,ai_units=10000*b.UNIT-b.STUDY_COST))
    last=b.reserve_model("a","study")
    assert not b.status("b","dialog")["calls"] and not b.status("b")["answer_available"]
    with pytest.raises(ledger.BudgetUnavailable):
        b.reserve_model("b","answer_trial")
    b.settle(last,"a",None)
    assert b.status("a","study_trial")["used"]==10000 and not b.status("a")["study_available"]
    assert not b.status("a","answer")["calls"]
    with patch.object(ledger,"today",return_value=day+1):
        assert b.status("a","study_trial")["used"]==0


def test_revision_must_use_new_excerpt_in_rewritten_body_not_only_in_its_notes():
    rows=[*sample_loop()["facts"],{"kind":"论文正文","title":"A critical discussion."}]
    def check(body):
        revised=("【补查答复】研究仍有局限[3]。\n【修订稿】"+body+
                 "\n【策展建议】两种读法[1][2]。\n【改动说明】补充了批评[3]。")
        return " ".join(d.revision_warnings(revised,RAW,rows,[3],False))
    assert "没有结合" in check("直接沿用原来的回答[1][2]。")
    assert "出版年" in check("该书在1979年出版[1]。补充的文献讨论了一项限制[3]。")
    assert "书目记录" in check("书目证明了作者的论证方法和因果机制[2]。新限制[3]。")
    assert not check("研究还涉及遗漏因素[1][3]。材料未说明这项批评是否直接针对原书的结论。")
    lines=["方向｜讨论","目标｜补查修订","依据｜论文正文 · 研究"]
    assert not d.prose.inspect("方法论涉及因果关系[1]。",lines,False)["warnings"]
    assert d.prose.inspect("两位学者有师承关系[1]。",lines,False)["warnings"]


def test_cited_paragraph_excludes_duplicate_and_unrelated_following_sentences():
    state=sample_loop()
    pin=next(iter(state["_paragraphs"].values()))
    original=pin["next"][0]
    pin["next"]=[original,original,"There were also many other arguments in the same discipline."]
    result=d.follow.follow_question("[1] 控制比较有哪些问题？",state["facts"],state["_paragraphs"])
    assert [p["title"] for p in result]==[original]
    assert not d.follow.follow_question("[1] 控制比较\n有哪些问题？",state["facts"],state["_paragraphs"])

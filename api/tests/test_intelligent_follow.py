"""Public evidence and permission checks. No external requests, model calls or OCR."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from django.core.cache import cache

from catalog.services import intelligent_access as access
from catalog.services import intelligent_discovery as d
from catalog.services import intelligent_follow as follow
from catalog.services import intelligent_public_read as net
from catalog.services import intelligent_originals as local
from .test_intelligent_citations import article, book, guard, TITLE, outline_source, ai

pytestmark = pytest.mark.django_db
BOOK = "Histories of Cities"
NAME = "Example Writer"
DOI = "10.12345/paper.1"
LICENSE = "https://creativecommons.org/licenses/by/4.0"
PDF = "https://sociologica.unibo.it/article/download/1111/2222"
ACTOR = SimpleNamespace(pk="test")
QUERY = {"filter":"doi:"+DOI,"rows":1}


@pytest.fixture(autouse=True)
def clean_state():
    cache.clear()
    with patch.object(net.httpx,"stream",side_effect=AssertionError("no web access")):
        yield
    cache.clear()


def busy(code, wait=None):
    headers={} if wait is None else {"retry-after":wait}
    return httpx.HTTPStatusError("busy",request=httpx.Request("GET","https://example.org"),
                                  response=httpx.Response(code,headers=headers))


def citation(doi=DOI):
    return {"type":"journal-article","DOI":doi,"title":["An Interview with Example Writer"],
            "author":[{"family":"Example"},{"family":"Writer"}],
            "ISSN":["1234-567X"], "published":{"date-parts":[[2010]]},"container-title":["Test Journal"],
            "license":[{"URL":LICENSE,"content-version":"unspecified"}],
            "link":[{"URL":PDF,"content-type":"application/pdf"}]}


def test_server_pause_and_cross_source_fallback():
    notes=[]
    with patch.object(net,"fetch",side_effect=[busy(429,"26276"),{"resultList":{"result":[{"doi":DOI}]}}]) as fetch:
        assert net.get("crossref",ACTOR,notes,**QUERY) is None
        assert net.get("crossref",ACTOR,notes,rows=7) is None
        assert net.get("europepmc",ACTOR,notes,query="Example")
        assert fetch.call_count==2 and "限流" in notes[0]
        assert cache.get(access.pause_key("crossref"))>datetime.now(timezone.utc).timestamp()+26000
        assert access.cooldown("crossref",busy(429,"2"))>26000
        assert access.cooldown("other",busy(503,"27"))==27
        assert 86<=access.cooldown("third",busy(429,format_datetime(datetime.now(timezone.utc)+timedelta(seconds=90))))<=90


def test_no_header_backoff_and_do_not_cache_transient_empty():
    assert access.cooldown("test",busy(429))==180
    assert access.cooldown("test",busy(429))==360
    assert access.cooldown("test",busy(403))==0
    with patch.object(net,"fetch",side_effect=[busy(429,"2"),{"message":{"items":[citation()]}}]) as fetch:
        assert net.get("crossref",ACTOR,[],**QUERY) is None
        cache.delete(access.pause_key("crossref"))
        assert net.get("crossref",ACTOR,[],**QUERY)["message"]["items"]
        cache.set(access.pause_key("crossref"),1,60)
        assert net.get("crossref",ACTOR,[],**QUERY)["message"]["items"]
        assert fetch.call_count==2


def test_reuse_last_success_during_cooldown_without_merging_queries():
    with patch.object(net,"fetch",return_value={"message":{"items":[citation()]}}) as fetch:
        data=net.get("crossref",ACTOR,[],**QUERY)
        assert data
        cache.set(access.pause_key("crossref"),1,60)
        get=cache.get
        with patch.object(cache,"get",side_effect=lambda key:get(key) if key.endswith(":last") or "pause:" in key else None):
            notes=[]
            assert net.get("crossref",ACTOR,notes,**QUERY)==data
            assert any("24 小时" in note for note in notes) and net.get("crossref",ACTOR,notes,rows=3) is None
        assert fetch.call_count==1


def test_model_can_only_rank_existing_identifiers():
    assert not d.plan_terms('{"names":[],"research":[],"local":[],"follow":["https://x.example"]}')
    assert not d.plan_terms('{"names":[],"research":[],"local":[],"follow":["C1"],"save":true}')
    plan=d.plan_terms('{"names":[],"research":[],"local":[],"follow":["C4","C4","C6","C1"]}')
    assert plan["follow"]==["C4","C6","C1"]
    rows=[dict(ref=f"C{i+1}",kind=k,license="") for i,k in enumerate(follow.KINDS)]
    chosen=follow.chosen(rows,plan)
    assert [r["ref"] for r in chosen if r["picked"]]==["C4","C1"]
    assert len(chosen)==4


def test_batch_uses_one_query_and_only_expected_dois():
    other="10.1234/other"
    data={"message":{"items":[citation(),citation("10.1234/unknown")]}}
    with patch.object(net,"get",return_value=data) as call:
        records=follow.batch_records([DOI,DOI,other,"http://localhost"],ACTOR,[])
        assert list(records)==[DOI]
        assert call.call_count==1 and call.call_args.kwargs["rows"]==2
        assert set(call.call_args.kwargs["filter"].split(","))=={"doi:"+DOI,"doi:"+other}
    card=follow.journal(citation(),BOOK,NAME)
    assert follow.detail(card,BOOK,NAME,records)
    assert not follow.detail(dict(card,author="Someone"),BOOK,NAME,records)


def test_one_more_hop_keeps_origin_and_discards_irrelevant():
    paper=dict(citation(),title=["Further work on "+BOOK])
    initial=dict(citation(),reference=[{"DOI":DOI}]*45+[{"DOI":"10.1234/unrelated"}])
    row=dict(ref="C2",doi="10.12345/initial",picked=True)
    with patch.object(follow,"batch_records",return_value={DOI:paper,"10.1234/unrelated":dict(citation(),title=["Something else"])}) as send:
        result=follow.trail([(row,initial)],BOOK,NAME,ACTOR,[])
        assert len(result)==1 and result[0]["via"]=="C2" and result[0]["doi"]==DOI
        assert send.call_count==1 and len(send.call_args.args[0])==2


def test_pdf_handles_doi_license_and_speaker():
    record=citation()
    row=follow.journal(record,BOOK,NAME)
    assert net.pdf_host(PDF) and not net.pdf_host(PDF+"?go=https://example.org")
    for url in [PDF+"/../1",PDF+"#2","http://127.0.0.1","https://user@sociologica.unibo.it/article/download/1/2"]:
        assert not net.pdf_host(url)
    line="I wrote Histories of Cities after inspecting the original documents in three different archives."
    with patch.object(net,"get",return_value=[DOI+" "+LICENSE,line]) as fetch:
        result=follow.pdf_pin(row,record,BOOK,NAME,ACTOR,[])
        assert result["link"].endswith("#page=2") and result["excerpt"]==line
        fetch.return_value=["10.1111/other "+LICENSE,line]
        assert not follow.pdf_pin(row,record,BOOK,NAME,ACTOR,[])
        fetch.return_value=[DOI+" CC BY-NC 4.0",line]
        assert not follow.pdf_pin(row,record,BOOK,NAME,ACTOR,[])
        fetch.return_value=[DOI+" "+LICENSE,line]
        assert not follow.pdf_pin(row,dict(record,author=[{"family":"Unknown"}]),BOOK,NAME,ACTOR,[])


def test_nc_book_review_has_only_a_locator_not_an_excerpt():
    record=dict(citation(),title=["Book Review: Example Writer "+BOOK],license=[])
    row=follow.journal(record,BOOK,NAME)
    page=DOI+" CC BY-NC 4.0. "+BOOK+". Writer explains a comparison of three political histories in this recent book."
    with patch.object(net,"get",return_value=[page]):
        hit=follow.pdf_pin(row,record,BOOK,NAME,ACTOR,[])
        assert hit["pin"].startswith("书评正文") and not hit["excerpt"] and "BY-NC" in hit["license"]


def test_pmc_requires_identical_licensed_document_with_a_body_match():
    row=dict(doi=DOI,pmc="PMC77",title="Sample Paper",license="cc by")
    header=dict(text=row["title"],infons={"article-id_pmc":"PMC77","article-id_doi":DOI,
        "license":"Creative Commons Attribution 4.0 International License","type":"title"})
    hit=dict(text="Scholars have criticized the historical comparison in Histories of Cities for different reasons.",
             infons={"type":"paragraph","section_type":"METHODS"},offset=317)
    with patch.object(net,"get",return_value=[{"documents":[{"id":"PMC77","passages":[header,hit]}]}]):
        assert "317" in follow.pmc_pin(row,BOOK,NAME,ACTOR,[])["pin"]
        hit["infons"]["section_type"]="REF"
        assert not follow.pmc_pin(row,BOOK,NAME,ACTOR,[])
        hit["infons"]["section_type"]="METHODS"
        header["infons"]["article-id_doi"]="10.4321/other"
        assert not follow.pmc_pin(row,BOOK,NAME,ACTOR,[])


def test_single_doi_twice_is_not_independent_and_date_is_not_authorship():
    facts=[dict(kind="论文正文",source="Europe PMC",url="https://doi.org/"+doi,doi=doi,
                title="A study of comparison in the social sciences.",author="Example",year="2000")
           for doi in (DOI,"10.1234/other")]
    facts[0]["additional"]=dict(excerpt="The work is discussed at length in this paragraph.",link=facts[0]["url"],pin="文内")
    raw="学术编纂\n文章提及相关研究[1][2]。\n策展方案\n甲[1]\n乙[2]\n待查\n第三篇。"
    assert d.sections(raw)
    with patch.object(d.prose,"generate",return_value=dict(text=raw,warnings=[],limited=False)):
        state=dict(title=BOOK,notes=[],facts=facts,readings=[{}],steps=[])
        d.synthesize(state,None)
        assert state["raw"]==raw and "options" not in state and state["review"]
    assert d.review_notes("该书在1979年撰写。",facts)
    assert not d.review_notes("论文中引用（1979）。",facts)
    assert not d.prose.inspect("学者讨论批判实在论[1]。",["方向｜讨论","依据｜记录"],False)["warnings"]


def test_original_pins_are_private_live_and_revision_checked(article,admin_user):
    _,_,span,asset,_=article
    body="这份材料描述了当时的集市活动。"*4+"作者还在这里讨论比较历史分析和地方制度。"
    page=span.page
    page.text=body
    page.save()
    span.start_offset=0
    span.end_offset=len(body)
    span.original_text=body
    span.save()
    terms=local.search_terms(TITLE,{"local":[TITLE],"research":["comparative historical analysis"]})
    assert terms==["比较历史"]
    pages=local.originals(TITLE,terms,admin_user)
    assert len(pages)==1 and terms[0] in pages[0]["excerpt"] and "revision=" in pages[0]["url"]
    assert not local.originals(TITLE,terms,SimpleNamespace(is_active=False))
    page.text="已更换的文本"
    page.save()
    assert not local.originals(TITLE,terms,admin_user)
    with patch.object(local,"published_copies",return_value=[asset.edition,asset.edition]):
        assert not local.originals(TITLE,terms,admin_user)


def test_check_question_follows_only_the_cited_paragraph_and_not_the_model_payload():
    first="The criticism of controlled comparison has persisted for many years in urban research."
    more="Some readers say controlled comparison can miss interactions between several distinct factors."
    paragraph=first+" "+more
    pin="论文正文 · BioC 段落起点 12"
    context={DOI:dict(excerpt=first,pin=pin,pmc="PMC77",next=follow.nearby(paragraph,first))}
    row=dict(doi=DOI,kind="论文正文",pin=pin,title=first,source="Europe PMC",author="Writer",year="2023",
             url="https://doi.org/"+DOI)
    text="学术编纂\n方法仍有争议[1][2]。\n策展方案\n比较[1]\n历史[2]\n待查\n对控制比较有哪些批评？"
    state=dict(title=BOOK,notes=[],facts=[row,dict(row,doi="10.1111/other",url="https://doi.org/10.1111/other")],
               steps=[],_paragraphs=context)
    with patch.object(d.prose,"generate",return_value=dict(text=text,warnings=[],limited=False)) as call:
        d.synthesize(state,None)
        assert call.call_count==1 and more not in str(call.call_args.args[0])
        found=state["followup"]["passages"]
        assert len(found)==1 and found[0]["title"]==more and found[0]["index"]==1
        assert "/PMC77/#:~:text=" in found[0]["link"] and state["raw"]==text
    assert not follow.follow_question("有哪些批评？",[row],context)
    assert not follow.follow_question("对控制比较有哪些批评？",[dict(row,pin="another paragraph")],context)
    assert not follow.follow_question("对控制比较有哪些批评？",[dict(row,kind="外文版本")],context)


def test_journal_timeout_can_use_independently_verified_summary():
    record=citation()
    excerpt="Example Writer compares the original archives with three earlier studies in an interview."
    record.update(abstract=excerpt,resource={"primary":{"URL":"https://sociologica.unibo.it/article/view/1111"}})
    row=follow.journal(record,BOOK,NAME)
    landing=dict(texts=[excerpt],license=LICENSE,doi=DOI)
    with patch.object(net,"get",side_effect=[None,landing]) as calls:
        hit=follow.read(row,BOOK,NAME,record,ACTOR,[])
        assert hit["pin"]=="刊方摘要" and hit["excerpt"]==excerpt
        assert follow.read(row,BOOK,NAME,record,ACTOR,[])==hit and calls.call_count==2
    for altered in (dict(landing,license="CC BY-NC"),dict(landing,texts=["different"]),dict(landing,doi="10.9876/other")):
        with patch.object(net,"get",return_value=altered):
            assert not follow.summary_pin(row,record,BOOK,NAME,ACTOR,[])


def test_fallback_only_uses_authenticated_english_names_and_rejects_injected_targets(settings):
    settings.STL_INTELLIGENT_FOLLOW=False
    with patch.object(net,"get",side_effect=AssertionError):
        assert follow.candidates({"names":[BOOK],"people":[NAME]},ACTOR,[])==[]
        settings.STL_INTELLIGENT_FOLLOW=True
        assert follow.candidates({"names":[BOOK],"people":["https://example.org"]},ACTOR,[])==[]
    for provider, suffix in [("crossref","/10.1234/../credentials"),("bioc","PMC77/../../"),("sociologica.unibo.it","https://other.edu/a")]:
        with pytest.raises(ValueError):
            net.fetch(provider,suffix,{})


def test_lead_doi_is_rechecked_without_fetching_a_general_web_link():
    assert follow.lead_ids([{"url":"https://example.org/10.12345/paper.1"},
                            {"url":"https://doi.org/"+DOI},{"doi":DOI.upper()},
                            {"url":"https://doi.org/"+DOI+"?untrusted"}])==[DOI]
    record=citation()
    state=dict(steps=[],candidates=[],authority=dict(names=[BOOK],people=[NAME]),plan={},
               notes=[],facts=[],leads=[dict(url="https://doi.org/"+DOI)])
    with patch.object(follow.src,"enabled",return_value=True), \
         patch.object(net,"get",return_value={"message":{"items":[record]}}) as request, \
         patch.object(follow,"read",return_value=None):
        follow.enrich(state,ACTOR)
        request.assert_called_once_with("crossref",ACTOR,[],filter="doi:"+DOI,rows=1)
        assert state["readings"][0]["ref"]=="D1" and state["facts"]==[]
        assert not state["readings"][0]["picked"]
    secondary=[]
    follow.supplement({DOI:record},secondary,BOOK,NAME,"R",1)
    assert secondary[0][0]["ref"]=="R1" and not secondary[0][0]["picked"]


@pytest.mark.parametrize("code",(403,404))
def test_access_denial_and_withdrawal_cannot_resurrect_a_cached_result(code):
    with patch.object(net,"fetch",side_effect=busy(code)), \
         patch.object(cache,"get",side_effect=lambda k:{"old":True} if k.endswith(":last") else None):
        assert net.get("crossref",ACTOR,[],**QUERY) is None

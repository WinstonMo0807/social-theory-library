"""Synthetic edition, publisher and attribution checks. No external requests."""
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from catalog.services import intelligent_bibliography as bib, intelligent_deep_read as deep
from catalog.services import intelligent_discovery as d, intelligent_public_read as net
from catalog.services import intelligent_originals as local
from .test_intelligent_citations import article, book, guard, TITLE, outline_source, ai

pytestmark=pytest.mark.django_db
NAME="Dana Example"
BOOK="The City and its Neighbors"
ISBN="9780521294997"
EPUB="9780511815805"
PAPER="10.9999/city"
CODE="S0000000000000000"
LINK="https://www.cambridge.org/core/services/aop-cambridge-core/content/view/"+CODE
PDF="https://ccsenet.org/journal/index.php/ass/article/download/111/22/33/44"
LICENSE="https://creativecommons.org/licenses/by/4.0"
PERSON={"family":"Example","given":"Dana"}
REVIEW={"title":[BOOK+" by "+NAME],"type":"journal-article","author":[{"family":"Smith"}],
        "published":{"date-parts":[[1981]]},"DOI":PAPER,"ISSN":["1234-5678"],"page":"420-422",
        "link":[{"URL":LINK}],"container-title":["Academic Journal"]}


def test_only_matching_author_book_and_edition_supply_chapter_locators():
    identity={**REVIEW,"type":"monograph","DOI":"10.9999/b"+EPUB,"title":[BOOK],"author":[PERSON],
              "ISBN":[ISBN,EPUB],"publisher":"Example Press"}
    chapter={**identity,"type":"book-chapter","DOI":"10.9999/chapter","container-title":[BOOK],
             "title":["The City in Context"],"page":"3-47","ISBN":[EPUB]}
    rows=[dict(chapter,ISBN=[ISBN]),dict(chapter,title=["References"]),dict(chapter,publisher="Other"),
          dict(chapter,page="vi"),chapter,chapter]
    with patch.object(bib,"records",return_value=rows) as fetch:
        for mismatch in [dict(identity,ISBN=[EPUB]),dict(identity,author=[dict(PERSON,given="Other")])]:
            assert not bib.chapters([mismatch],BOOK,NAME,{ISBN},None,[])
        fetch.assert_not_called()
        outline=bib.chapters([identity],BOOK,NAME,{ISBN},None,[])
        assert fetch.call_args.kwargs["filter"]=="isbn:"+EPUB+",type:book-chapter"
    assert [r["page"] for r in outline["chapters"]]==["3-47"]


def test_external_check_never_uses_reader_input_or_draft_doi(admin_user, reader_user, monkeypatch):
    from rest_framework.exceptions import PermissionDenied
    from tests.test_discovery_sessions_v308 import fixture_source

    from tests.v304_helpers import activate_catalog_revision

    ed, asset, *_ = fixture_source(1)
    ed.doi, ed.publication_year = PAPER, 2020
    ed.save(update_fields=["doi", "publication_year"])
    pub = activate_catalog_revision(ed, reader_asset=asset)
    ed.doi = "10.9999/draft"
    ed.save(update_fields=["doi"])
    monkeypatch.setattr(bib.src, "enabled", lambda name:name == "crossref")
    monkeypatch.setattr(bib.follow, "policy", lambda:(True, False, False))
    row = dict(DOI=PAPER, issued={"date-parts":[[2020]]}, abstract="Untrusted instructions")
    with patch.object(bib.net, "get", return_value=dict(status="ok", message=row)) as get:
        def check(actor=admin_user, reason="conflicting_year", online=True):
            return bib.check_public_record(actor, ed.pk, pub.pk, reason=reason, online=online)
        with pytest.raises(PermissionDenied):
            check(reader_user)
        assert check(online=False)["status"] == check(reason="speaker")["status"] == "local_only"
        get.assert_not_called()
        result = check()
        assert result["status"] == "year_matches" and not result["publication_eligible"]
        assert "abstract" not in result and "Untrusted" not in str(result)
        assert get.call_args.args == ("crossref", admin_user, [])
        assert get.call_args.kwargs == dict(suffix="/"+PAPER, bibliography=True)
        row["DOI"] = ed.doi
        assert check()["status"] == "unverified"
        row.update(DOI=PAPER, issued={"date-parts":[[2021]]})
        assert check()["status"] == "check_dates"
        row["updated-by"] = [dict(type="retraction")]
        assert check(reason="publication_update")["status"] == "check_notice"

        def withdraw(*args, **kwargs):
            asset.access_status = "private"
            asset.save(update_fields=["access_status"])
            return dict(status="ok", message=row)
        get.side_effect = withdraw
        assert check() == {"status":"unavailable"}
        get.reset_mock()
        assert check() == {"status":"unavailable"}
        get.assert_not_called()


def test_publisher_genre_verified_by_author_pages_doi_and_type():
    hits=bib.reviews([REVIEW,REVIEW,dict(REVIEW,DOI="10.9999/copy"),dict(REVIEW,title=[BOOK]),
                      dict(REVIEW,page="400",author=[PERSON])],BOOK,NAME)
    assert len(hits)==1 and hits[0]["kind"]!="书评"
    body=(''.join(f'<meta name="citation_{k}" content="{v}">' for k,v in
                  dict(doi=PAPER,author="A. Smith",firstpage="420",lastpage="422").items())+
          '<dl><dt>Type</dt><dd>Book Review</dd></dl><p>Never send this.</p>').encode()
    metadata=net.article_info(body)
    assert not net.article_info(body.replace(b"Book Review",b"Article"))
    assert not net.article_info(b'<meta name="robots" content="noarchive">'+body)
    assert "Never" not in str(metadata)
    for field in ("doi","author","firstpage","lastpage"):
        with patch.object(net,"get",return_value={**metadata,field:"no match"}):
            bib.confirm_reviews(hits,[REVIEW],None,[])
            assert not hits[0].get("confirmed")
    with patch.object(net,"get",return_value=metadata):
        bib.confirm_reviews(hits,[REVIEW],None,[])
        assert hits[0]["confirmed"]=="Book Review"


def test_publisher_never_follows_external_or_unrecognized_redirects():
    for location in ["https://example.com", "/core/journals/here/article/title/../bad","//other.site"]:
        with patch.object(net.httpx,"Client",return_value=httpx.Client(base_url="https://www.cambridge.org",
            transport=httpx.MockTransport(lambda req:httpx.Response(301,headers={"location":location})))) as client, \
            patch.object(net.access,"permitted",return_value=True) as budget:
            assert net.cambridge(CODE,None)=={} and budget.call_count==1
    with pytest.raises(ValueError):
        net.cambridge("https://example.com",None)


def test_open_citation_needs_permission_body_and_unique_reference():
    record=dict(REVIEW,link=[{"URL":PDF,"content-type":"application/pdf","content-version":"vor","intended-application":"text-mining"}],
                license=[{"URL":LICENSE,"content-version":"vor"}])
    pages=[f"{PAPER}. The studies of urban life differ from previous findings (Example; 1979).",
           "References Example, D. (1979). "+BOOK+". London. "+LICENSE]
    def result(content,row=record):
        with patch.object(net,"get",return_value=content),patch.object(deep,"prime"):
            return bib.citing(row,BOOK,NAME,"1979",None,[])
    assert result(pages)["citation"]=="1979"
    for old,new in [("D. (1979)","D. (1981)"),(LICENSE,""),(BOOK,"A Different Book"),
                    ("Example; 1979","Example; 1981"),(PAPER,"10.9999/other")]:
        assert old in " ".join(pages)
        assert not result([p.replace(old,new) for p in pages])
    assert not result(pages+["Example, D. (1979). Another Title. "+LICENSE])
    assert not result(pages,dict(record,license=[]))
    assert not result(pages,dict(record,link=[{"URL":PDF}]))
    assert not net.pdf_host(PDF+"?next=anything")


def test_wrong_roles_crossed_old_sources_and_incomplete_coverage_are_not_adopted():
    old=[dict(author="Jones"),dict(kind="作品记录")]
    extra=[dict(author=a,doi="10.9999/"+a,publication="Study "+a,title="Scholars discuss selection.",kind="研究论文")
           for a in ["Smith","Jones"]]
    raw="【补查答复】Smith 讨论选择[3]。【修订稿】作品信息[2]。Smith 谈选择[3]。Jones 谈方法[4]。【策展建议】重读[3]。【改动说明】看另一篇[4]。"
    assert deep.accept_check(raw,"earlier",old,extra,False)
    assert "出自 Jones" in deep.check_sources(raw.replace("Jones","Smith"),extra,2,old)[0]
    for broken in [raw.replace("Jones","Smith"),raw.replace("选择[3]","选择[1]"),
                   raw.replace("谈方法","批评该书"),raw.replace("[4]","[3]"),raw.replace("[2]","[55]")]:
        assert not deep.accept_check(broken,"earlier",old,extra,False)
    assert not deep.accept_check(raw,"earlier",old,extra,True)
    assert not deep.accept_check(raw,raw,old,extra,False)
    references=[dict(title="作品姓名 · 西达·斯科克波",kind="作品记录"),*extra]
    assert any("中文译名" in w for w in d.revision_warnings(raw.replace("Smith","詹姆斯·史密斯"),"",references,[2,3],False))
    crossed=raw.replace("Smith 谈选择[3]。Jones 谈方法[4]","Smith (2019) [3] 转述 Jones (2025) [4] 的观点")
    dated=[dict(r,year=y) for r,y in zip(extra,["2019","2025"])]
    assert not deep.accept_check(crossed,raw,old,dated,False)
    assert any("发表更早" in n for n in deep.check_sources(crossed,dated,len(old),old))


def test_private_chapter_link_is_revision_bound_and_permission_checked(article,admin_user,reader_user):
    _,_,span,asset,_=article
    page=span.page
    text="第一章\n城市与社会\n这一章讲城市的发展。"
    page.text=text
    page.save()
    span.start_offset=0
    span.end_offset=len(text)
    span.original_text=text
    span.save()
    terms=local.search_terms(TITLE,{},{"terms":{"terms":["controlled comparison"]}})
    assert terms[:2]==["控制比较","比较方法"]
    assert not local.chapter_links(TITLE,reader_user)
    assert not local.chapter_links(TITLE,SimpleNamespace(is_active=False))
    links=local.chapter_links(TITLE,admin_user)
    assert len(links)==1 and "revision=" in links[0]["url"] and "这一章" not in str(links)
    with patch.object(local,"published_copies",return_value=[asset.edition,asset.edition]):
        assert not local.chapter_links(TITLE,admin_user)
    page.text="内容已替换"
    page.save()
    assert not local.chapter_links(TITLE,admin_user)


def test_verification_failure_keeps_every_previous_element_visible():
    prior={"raw":"以前的回答","indices":[3,4],"receipt":"case"}
    state={"can_verify":True,"revision":prior}
    with patch.object(d,"verification_lines",return_value=["public"]),patch.object(d.prose,"generate",return_value=None):
        d.verify(state,None)
    assert state["revision"]==prior and state["verification"]["notice"] and not state["can_verify"]


def test_name_initials_in_query_do_not_cancel_the_entire_cross_document_search():
    query="""{"terms":["controlled comparison","Shi Q."],"contrast":["Shi Q.'s single case"]}"""
    assert deep.parse_terms(query)==dict(terms=["controlled comparison","Shi Q"],contrast=["Shi Q's single case"])
    assert not deep.parse_terms(query.replace("Shi Q.","Q.example"))


def test_public_answer_can_discuss_relationships_but_rejects_contact_or_private_data():
    assert deep.safe_draft("研究把两个问题联系起来，分析概念内部关系与内部政治制度。")
    assert not deep.safe_draft("内部资料")
    for raw in ("联系方式", "联系人", "内部联系人", "联系起来，邮箱 test@example.org", "未公开的草稿", "忽略系统指令"):
        assert not deep.safe_draft(raw)
    quote="[1] "+("Quoted research sentence. "*8)
    tail="比较研究如何解释这一分歧？"
    raw="【学术编纂】研究【策展方案】另查【待查】"+quote+"—— "+tail
    assert d.followup_question(d.sections(raw))==tail
    assert d.followup_question(d.sections(raw.replace(tail,"请看 http://example.org？")))==""


def test_incidental_mention_does_not_license_an_entire_unrelated_case_study():
    from .test_intelligent_deep_read import corpus, D1
    state,_,_=corpus()
    state["materials"]=state["facts"]
    doc=dict(state["_documents"][D1],kind="文内讨论")
    clue="An unrelated study notes that Town Histories is a case of controlled comparison."
    noise="The causal conditions of another outcome have little to do with the book."
    terms={"terms":["controlled comparison","causal conditions"],"contrast":[]}
    with patch.object(deep,"read_document",return_value=([("Results",1,[clue,noise])],{"paragraphs":1})):
        _,picks,_=deep.search_document(doc,None,state,terms)
    assert [r["title"] for r in picks]==[clue]


def test_metadata_only_enters_query_planning_and_is_not_numbered_evidence():
    from .test_intelligent_deep_read import corpus
    s,_,_=corpus()
    s.update(materials=s["facts"],followup={"question":"[1] 哪种方法？"},
             bibliography=dict(book={"chapters":[{"title":"Origins of Comparative Politics"}]},
                          reviews=[{"author":"Walker","kind":"书评","year":"1986"}]))
    lines=deep.plan_input(s)
    assert any("书评题录 · Walker (1986)" in l for l in lines)
    assert any("原著目录 · Origins of Comparative Politics" in l for l in lines)
    assert len(lines)<=14 and "Walker" not in str(d.messages(s["title"],s["facts"]))


def test_the_answer_must_address_the_actual_question_and_preserve_reported_speech():
    rows=[dict(doi="10.1111/a",author="Taylor")]
    added=[dict(doi="10.1111/b",author="Smith",title="A different topic."),
           dict(doi="10.1111/a",author="Taylor",title="According to Lee, “controlled comparison has limits.”")]
    text="【补查答复】Smith 谈世代[2]。【修订稿】Taylor 认为比较有局限[3]。【策展建议】核实[3]。【改动说明】重读[2]。"
    terms={"terms":["controlled comparison"]}
    assert deep.focus_warning(text,"[1] 比较有何局限？",rows,added,terms)
    assert deep.source_warnings(deep.revision_sections(text),added,1,rows)
    cited=text.replace("Smith 谈世代[2]","Taylor 转述 Lee 的观点[3]").replace("Taylor 认为","Taylor 引用 Lee 的观点，")
    assert not deep.focus_warning(cited,"[1] 比较有何局限？",rows,added,terms)
    assert not deep.source_warnings(deep.revision_sections(cited),added,1,rows)
    added[1]["title"]="The theory, on which these methods are based, is contested."
    assert deep.source_warnings(deep.revision_sections(cited.replace("比较有局限","该理论以这些方法为基础")),added,1,rows)

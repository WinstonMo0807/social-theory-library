"""Two authorized editions. Synthetic text only, with real scans and evidence identifiers."""
from copy import deepcopy

import pytest

from catalog.services.academic_links import MentionIndex
from catalog.services.academic_reading import Volume, Page, digest
from catalog.services.research import book_review, reading_terms as rt
from catalog.services.retrieval import scholarly_context as ctx


def watch():
    pass


def terms(*rows):
    return MentionIndex(dict(generation=1,entries=[
        dict(term=word,kind="knowledge_node",target=identity,key=str(i),trust="verified")
        for i,(word,identity) in enumerate(rows)]))


def edition(index,ed,text,quote="",role="supports",flag=False,work=None,hide=False):
    src = {k:ed+k for k in ("work","rev","asset","revision","scope")}
    src.update(pages=1,edition=ed,work=work or ed)
    book = Volume(src,[Page(1,ed+"page","i",text,digest(text))],[])
    guide = ctx.compile_guide(book,index,index.scan(book,watch),watch)
    packets = []
    visible = set()
    if quote:
        start = text.index(quote)
        ref = book.evidence([(1,start,start+len(quote))])
        parent = book.evidence([(1,0,len(text))])
        part = dict(role=role,parent=parent,ref=ref)
        data = dict(state="machine_candidate",edition=ed,approval="unreviewed",speaker_verified=False,
                    voice="未明",input=ed+"input",response=ed+"response",model="model",revisit=[],
                    initial=ed+"first",initial_response=ed+"first_reply",
                    publication_eligible=False,retrieval_eligible=False,question="机器拟问",statement="附会",
                    scope="",evidence=[dict(role=role,ref=ref)])
        uid = digest(data)
        if not hide:
            visible.add(uid)
        record = dict(source=dict(edition=ed),context=[parent],
                      coverage=[dict(id=parent["id"],state="原文异常" if flag else "有待核提案")],
                      entries=[dict(unit=dict(data,id=uid),selected=[part])])
        packets = [dict(record,id=digest(record))]
    view = book_review.EditionReview(book,packets,visible,watch)
    return view,packets,guide,index,{"a","b"},watch


def pair(first,second,q=""):
    return list(rt.matches(rt.Edition(*first),rt.Edition(*second),q,watch))


def test_alias_from_qualified_evidence_to_unread_edition_and_backlinks():
    index = terms(("分层","stratification"),("分層","stratification"))
    a = edition(index,"a","但分层仅限于此。","分层仅限于此","qualifies")
    b = edition(index,"b","所谓分層。")
    row, = pair(a,b)
    graph,node,(left,right,line) = rt.bind(*row)
    assert node["role"]=="qualifies" and node["alias"] and node["direction"]=="across"
    assert not node["publication_eligible"] and not node["retrieval_eligible"] and not node["speaker_verified"]
    assert node in graph.backlinks(right["id"]) and node in graph.backlinks(left["id"])
    assert node["id"] in graph.affected([line["id"]])
    for key in (left["id"],right["id"],"arev","basset",node["subject"],"ainput","afirst_reply",index.fingerprint):
        assert rt.bind(*row,withdrawn={key}) is None
    assert rt.bind(*row,withdrawn={"other"})[1]==node
    assert node==rt.bind(*pair(b,a)[0])[1]
    card = rt.card(*row,{"a":"甲","b":"乙"})
    assert "限定" in card["text"] and "界定" in card["text"]
    assert {book.source["edition"] for book,_,_ in card["evidence"]}=={"a","b"}
    assert pair(a,b,"所谓") and not pair(a,b,"附会")


def test_no_conflation_of_names_and_no_inferred_succession_between_versions():
    index = terms(("分层","one"),("分层","two"),("分層","one"))
    a = edition(index,"a","分层。","分层")
    b = edition(index,"b","分層。",work="a")
    assert not pair(a,b)
    same = edition(index,"b","分层。",work="a")
    row, = pair(a,same)
    _,node,_ = rt.bind(*row)
    assert node["group"][0]=="literal" and node["direction"]=="edition" and not node["alias"]
    assert "predicate" not in node


def test_no_leads_from_nearby_paragraph_model_only_or_flagged_material():
    index = terms(("分层","target"),("附会","other"))
    b = edition(index,"b","分层。附会。")
    for a in (edition(index,"a","分层在别处。这里只讨论材料。","材料"),
              edition(index,"a","分层未定。","分层",hide=True),
              edition(index,"a","分层未定。","分层",flag=True),
              edition(index,"a","分层未定。","分")):
        assert not pair(a,b)


def test_both_directions_and_cursor_order_are_independent_of_terminology_in_other_books():
    index = terms(("概念","concept"))
    a = edition(index,"a","概念甲，概念乙。","概念甲")
    b = edition(index,"b","概念丙。概念丁。","概念丙")
    paths = pair(a,b)
    assert len(paths)==4 and paths[0][0].book.source["edition"]!=paths[1][0].book.source["edition"]
    assert len({rt.bind(*p)[1]["id"] for p in paths})==4
    assert not pair(a,b,"不存在")
    with pytest.raises(ValueError,match="different_scope"):
        pair(a,a)


@pytest.mark.parametrize("field",["snapshot","lexicon","page","missing","offset"])
def test_stale_locations_fail_closed(field):
    index = terms(("分层","target"))
    a = edition(index,"a","分层。","分层")
    b = deepcopy(edition(index,"b","论分层。"))
    guide = b[2]
    if field=="page":
        guide["pages"][0][1]="moved"
    elif field=="missing":
        guide["pages"].clear()
    elif field=="offset":
        guide["pages"][0][3][0][3][0][1]=0
    else:
        guide[field]="changed"
    with pytest.raises(ValueError):
        rt.bind(*pair(a,b)[0])


def raw(index,ed,pages):
    view = edition(index,ed,pages[0])[0]
    book = Volume(dict(view.book.source,pages=len(pages)),
                  [Page(i,ed+str(i),str(i),t,digest(t)) for i,t in enumerate(pages,1)],[])
    return rt.Quoted(book_review.EditionReview(book,[],set(),watch),[])


def test_literal_bypasses_lexicon_even_across_physical_pages_and_preserves_whitespace():
    index = terms()
    a = rt.Quoted(*edition(index,"a","描述一个问题。","一个问题")[:2])
    b = raw(index,"b",["另一个","问题在这里。"])
    query = rt.quotation("“一个问题”")
    row, = rt.quoted_matches(a,b,query,watch)
    _,node,(_,hit,line) = rt.bind(*row)
    assert len(hit["segments"])==2 and b.text(hit)==query and "问题在这里" in b.text(line)
    assert not rt.bind(*row,withdrawn={"brev"})
    assert node["group"][0]=="exact" and not node["alias"]
    assert not list(rt.quoted_matches(a,b,"一个 问题",watch))
    assert not list(rt.quoted_matches(a,raw(index,"b",["一个","  ","问题"]),query,watch))
    assert not list(rt.quoted_matches(a,b,"附会",watch))
    with pytest.raises(ValueError,match="empty_quote"):
        rt.quotation("「  」")


def test_direct_search_preserves_overlapping_hits_and_different_source_positions():
    index = terms()
    a = rt.Quoted(*edition(index,"a","甲甲甲","甲甲甲")[:2])
    b = raw(index,"b",["甲甲甲"])
    nodes = [rt.bind(*row)[1] for row in rt.quoted_matches(a,b,"甲甲",watch)]
    assert len({n["id"] for n in nodes})==4


def test_unlisted_source_word_proximity_supplement_is_distinct_from_aliases():
    from catalog.services.research import reading_echoes as echo
    index = terms()
    a = rt.Edition(*edition(index,"a","需要核实责任划分。","责任划分",role="opposes"))
    b = rt.Edition(*edition(index,"b","所谓责任划分是一个问题。"))
    assert not list(rt.matches(a,b,"",watch))
    item, = echo.compare(a,b,"责任",watch)
    assert item[2]=="definition" and item[-1]=="责任划分"
    links,node,_ = echo.bind(*item)
    assert node["id"] in links.affected([item[-2]["id"]])
    for ref in (item[-2]["id"],index.fingerprint,"basset","ainput"):
        assert echo.bind(*item,withdrawn=[ref]) is None
    card = echo.joint_card((item,),{"a":"一","b":"二"})
    assert list(echo.selected([item],"#四字"))==[item] and not list(echo.selected([item],"#较长"))
    with pytest.raises(ValueError,match="repeated_link"):
        echo.joint_card([item,item],{"a":"一","b":"二"})
    assert "反证" in card["text"] and "界定" in card["text"]
    assert not list(echo.compare(a,b,"附会",watch))
    c = rt.Edition(*edition(index,"c","所谓甲类，责任划分是一个问题。"))
    assert not list(echo.compare(a,c,"",watch))
    d = rt.Edition(*edition(index,"d","责任划分。"))
    assert not list(echo.compare(a,d,"",watch))


def test_multiple_source_drafts_do_not_multiply_target_passages_or_lose_readings():
    from catalog.services.research import reading_echoes as echo
    # Six separate proposals sharing the same clause, each with its own scope and immutable ID.
    index = terms()
    view,records,guide,*args = edition(index,"a","责任划分。","责任划分")
    base, = records
    record = {k:v for k,v in base.items() if k not in ("id","entries")}
    record["entries"] = []
    ids = set()
    for i in range(6):
        e = deepcopy(base["entries"][0])
        e["unit"].pop("id")
        e["unit"]["scope"] = str(i)
        uid = digest(e["unit"])
        e["unit"]["id"] = uid
        ids.add(uid)
        record["entries"].append(e)
    rows = [dict(record,id=digest(record))]
    source = book_review.EditionReview(view.book,rows,ids,watch)
    a = rt.Edition(source,rows,guide,*args)
    b = rt.Edition(*edition(index,"b","所谓责任划分是一个问题。"))
    results = list(echo.bundles(echo.compare(a,b,"",watch),watch))
    assert [len(r) for r in results]==[4,2]
    assert {v[3].unit for part in results for v in part}==ids
    cards = [echo.joint_card(r,{"a":"一","b":"二"}) for r in results]
    assert all(sum("乙 · 对读原句" in label for _,_,label in c["evidence"])==1 for c in cards)
    assert len({c["id"] for c in cards})==2
    assert sum(c["text"].count("待核释义") for c in cards)==6


def test_length_filter_is_optional_and_preserves_exact_larger_spans():
    from catalog.services.research import reading_echoes as echo
    index = terms()
    a = rt.Edition(*edition(index,"a","共同责任划分。","共同责任划分"))
    b = rt.Edition(*edition(index,"b","所谓责任划分是甲。所谓共同责任划分是乙。"))
    values = list(echo.compare(a,b,"",watch))
    assert {row[-1] for row in values}=={"责任划分","共同责任划分"}
    assert [r[-1] for r in echo.selected(values,"#较长")]==["共同责任划分"]
    assert [r[-1] for r in echo.selected(values,"#四字")]==["责任划分"]
    assert echo.filters("#四字 原问题")==("#四字","原问题")
    assert echo.filters("#四字以外")==("","#四字以外")


def test_query_variant_does_not_authorize_an_alias():
    vocab = terms(("分层","one"),("分層","one"))
    vocab.entries["0"]["role"]="search_variant"
    assert not pair(edition(vocab,"a","分层","分层"),edition(vocab,"b","分層"))

from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import scope_evidence as scope
from catalog.services.research.book_review import EditionReview
from .test_ordered_compilation import setup, bind, guard
from .test_context_reread import scenario


def analyze(*items):
    book,rows,packet,unit = setup()
    record = bind(book,rows,packet,*(dict(unit,**x) for x in items))
    view = EditionReview(book,[record],{e["unit"]["id"] for e in record["entries"]},guard)
    return view,record,scope.project(view,[record],guard)


def test_blank_field_is_not_the_absence_of_a_qualification():
    view,record,review = analyze(dict(范围="",释义="只有档案齐备才可作此比较。"),dict(范围="",限定=[],举例=[]))
    first,second = review.batches[0]
    assert first["tags"]==["blank","in_statement","inside","qualifies"]
    assert second["tags"]==["blank","outside"]
    assert first["hits"][0]["id"]==second["hits"][0]["id"]
    assert first["hits"][0]["roles"]==["qualifies"] and second["hits"][0]["roles"]==[]
    assert len(review.graph.backlinks(first["hits"][0]["id"]))==2
    assert not first["occurrence"] and not second["occurrence"]
    one, = scope.cards(view,review,"#同句另有 档案",guard)
    assert "稿 1" in one["text"] and "稿 2" not in one["text"]
    assert "在同句其他位置" in one["text"] and "只有档案齐备才可作此比较。" not in one["text"]
    assert not list(scope.cards(view,review,"#选段原话",guard))
    assert {r["id"] for r,_ in one["evidence"]} >= {first["hits"][0]["id"]}
    assert record["entries"][0]["unit"]["scope"]==""


@pytest.mark.parametrize("text,state,roles",[
    ("村落没有","selected",["illustrates"]),("比较收入","selected",["supports"]),
    ("档案齐备，才能","selected",["qualifies","supports"]),("档案","multiple",[]),
    ("人口外流","elsewhere",[]),("档案 齐备","layout",[]),("城镇与乡村","absent",[]),(" ","empty",[]),
])
def test_written_scope_exact_position_not_semantic_approval(text,state,roles):
    view,_,audit = analyze(dict(范围=text))
    n, = audit.batches[0]
    assert n["group"]==state and n["roles"]==roles
    assert not n["retrieval_eligible"] and not n["publication_eligible"] and not n["speaker_verified"]
    if n["occurrence"]:
        ref = audit.proofs[n["occurrence"]]
        assert "".join(view.book.verify(ref))==text
        if text=="村落没有":
            assert len(ref["segments"])==2
    else:
        assert state not in {"selected","elsewhere","partial"}


def test_partial_range_is_never_promoted_and_irrelevant_sibling_not_disclosed():
    view,record,audit = analyze(dict(范围="档案齐备，才能",限定=[]),dict(范围="档案齐备，才能"))
    a,b = audit.batches[0]
    assert a["group"]=="partial" and a["roles"]==["supports"] and "literal" not in a["tags"]
    assert b["group"]=="selected" and b["roles"]==["qualifies","supports"]
    subset = EditionReview(view.book,[record],{a["target"]},guard)
    pending = scope.project(subset,[record],guard)
    assert pending.batches==[[a]] and b["target"] not in pending.graph.incoming
    assert not list(scope.cards(subset,pending,"#选段原话",guard))
    assert not scope.project(EditionReview(view.book,[record],set(),guard),[record],guard).batches


def test_withdrawal_invalidates_the_dependent_output_and_not_the_book():
    view,record,audit = analyze(dict(范围="村落没有"))
    node, = audit.batches[0]
    before = deepcopy(record)
    for key in (view.book.source["asset"],view.book.snapshot,node["id"],node["target"],
                node["occurrence"],node["hits"][0]["id"],record["source"]["response"],
                record["context"][-1]["segments"][-1]["page_id"]):
        result = scope.project(view,[record],guard,withdrawn=[key])
        assert not result.proofs and not result.batches and not result.graph.nodes
    assert scope.project(view,[record],guard).batches==audit.batches
    assert record==before


def test_clipped_context_never_becomes_citable_body():
    b,rows,record = scenario()
    _,parents,_ = scope.marks.prepare(b,record)
    before = "".join(b.verify(record["context"][0]))
    text = "".join(b.verify(parents[0]))
    word = next(before[i:i+8] for i in range(len(before)-7) if before[i:i+8] not in text)
    assert scope.locate(b,parents,word,{})==("absent",None,[])


def test_modified_record_is_rejected():
    view,record,_ = analyze(dict(范围="村落"))
    for keys in ("cut","text","old","double"):
        copy = deepcopy(record)
        if keys=="cut":
            copy["entries"][0]["selected"][0]["ref"]["segments"][0]["start"] += 1
        if keys=="text":
            copy["entries"][0]["unit"]["scope"]="全国村落"
        if keys=="old":
            copy["id"]=digest("foreign")
        with pytest.raises(ValueError):
            scope.project(view,[copy,record] if keys=="double" else [copy],guard)


@pytest.mark.parametrize("line,expected",[
    ("以家庭为分析单位，统计年收入。","unit"),
    ("以學校為調查對象，逐人取樣。","population"),
    ("就迁出人口而言，统计基数不同。","perspective"),
    ("本调查覆盖1998年至2001年。","period"),
    ("在材料未齐备的情况下，不宜推断。","condition"),
    ("Results apply only to this sample.","restriction"),
    ("If the sample changes, conclusions may differ.","condition"),
    ("除了家庭作坊以外，另有集体工厂。","exception"),
])
def test_literal_range_markers(line,expected):
    spans = list(scope.wording(line))
    assert any(kind==expected and line[a:b].strip() for kind,a,b,_ in spans)


def test_bare_names_modals_and_single_dates_do_not_suggest_scope():
    assert not list(scope.wording("1956年。可能暂时到访青岛。"))
    assert not list(scope.wording("These figures may change."))
    assert any(flag for _,_,_,flag in scope.wording("这个论点并非只适用于本地人。"))
    assert scope.coverage(0,6,[(0,2,"supports"),(3,6,"qualifies")])==("partial",["supports","qualifies"])


def test_scope_properties_link_to_different_source_roles_without_combining_them():
    value = "对象：村落没有；分析单位：村落；时间：未明；地点：中国；条件：只有档案齐备"
    view,record,review = analyze(dict(范围=value))
    node, = review.batches[0]
    assert node["group"]=="structured" and not node["occurrence"]
    assert [(v["field"],v["where"]) for v in node["fields"]]==[
        ("对象","selected"),("分析单位","selected"),("时间","unknown"),
        ("地点","absent"),("条件","selected")]
    obj,unit,period,place,condition = node["fields"]
    assert obj["roles"]==unit["roles"]==["illustrates"] and condition["roles"]==["qualifies"]
    assert view.book.verify(review.proofs[obj["id"]])==["村落没","有"]
    assert not period["id"] and not place["id"]
    assert "literal" in node["tags"] and "check" in node["tags"]
    assert not scope.project(view,[record],guard,withdrawn=[condition["id"]]).batches
    card, = scope.cards(view,review,"#选段原话 中国",guard)
    assert "地点「中国」 · 可选正文内未逐字找到" in card["text"]
    assert "时间「未明」" in card["text"] and "条件「只有档案齐备」" in card["text"]
    assert value==record["entries"][0]["unit"]["scope"]


def test_bounds_duplicates_partial_labels_and_ambiguous_occurrences():
    value = "对象:档案;对象:比较收入;时间:无;另项:村落;地点:"
    view,_,review = analyze(dict(范围=value))
    n, = review.batches[0]
    assert [r["where"] for r in n["fields"]]==["multiple","selected","unknown","unparsed","unfinished"]
    assert not n["fields"][0]["id"] and not n["fields"][-1]["id"]
    assert "unclear" in n["tags"]
    long = "对象："+"甲"*48+"；时间："
    assert len(long)==55
    view,_,review = analyze(dict(范围=long))
    card, = scope.cards(view,review,"#字段写满",guard)
    assert "请核尾项是否完整" in card["text"] and "未写值或末尾未写完" in card["text"]
    for value in ("未知","无","未明确"):
        view,_,review = analyze(dict(范围=value))
        item, = review.batches[0]
        assert item["group"]=="unknown" and not item["occurrence"] and not item["fields"]


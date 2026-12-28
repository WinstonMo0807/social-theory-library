from copy import deepcopy

import pytest

from catalog.services.retrieval import chapter_sequence as seq, chapter_dialogue as logic, report_margin as margin
from catalog.services.retrieval import report_backlinks as links, edition_proofs as ep
from catalog.services.retrieval.page_witness import PageProjection
from .test_academic_reading import volume, guard, digest
from .test_continuous_reading import answer, family
from .test_reported_passages import compile_rows
from .test_wording_passages import named


def atlas(*headings):
    return dict(snapshot="same", runs=[dict(group=k, kind=t, parent=p, first=i, stop=i+1, slots=6,
                 start=[i+1,0], end=[i+1,80], gaps=[], flags=[]) for i,(k,t,p) in enumerate(headings)])


def test_partition_includes_nested_sections_exactly_once_and_keeps_barriers():
    source = atlas((None,"unassigned",None),("A","chapter","book"),("s","section","A"),
                   ("t","section","s"),("B","chapter","book"),("d","section","A"))
    source["runs"][2]["gaps"] = [4]
    source["runs"][2]["flags"] = ["structure_review"]
    before = deepcopy(source)
    pre,a,b,stray = seq.groups(source)
    assert a["runs"] == [1,2,3] and (a["first"],a["stop"],a["slots"])==(1,4,18)
    assert set(a["flags"])=={"image_gap","structure_review","separate_descendant"}
    assert b["runs"] == [4] and stray["flags"] == ["detached_section"] and pre["first"]==0
    assert source==before and [pre,a,b,stray]==seq.groups(source)


def test_nested_chapter_is_separate_and_cannot_certify_parent():
    source=atlas(("A","chapter",None),("B","chapter","A"),("S","section","B"))
    a,b=seq.groups(source)
    assert a["flags"]==["separate_descendant"] and b["flags"]==["nested_chapter"]
    assert b["runs"]==[1,2]


@pytest.mark.parametrize("fault", ["duplicate","cycle","gap","future"])
def test_invalid_tree_cannot_relabel_words(fault):
    source=atlas(("A","chapter",None),("s","section","A"))
    a,b=source["runs"]
    if fault=="duplicate":
        b["group"]="A"
    elif fault=="cycle":
        a["parent"]="A"
    elif fault=="future":
        a["parent"]="s"
    else:
        b["first"]=4
    with pytest.raises(ValueError):
        seq.groups(source)


def test_missing_portion_can_start_inside_a_page_and_end_on_another():
    book=volume("甲乙丙丁","戊己庚辛","壬癸")
    quote=book.evidence([(1,1,4),(2,0,4),(3,0,1)])
    old=book.evidence([(1,0,2),(1,3,4),(2,2,4),(3,0,2)])
    assert list(margin.difference(quote,old))==[(1,2,3),(2,0,2)]
    assert not list(margin.difference(quote,quote))


def test_extra_condition_is_not_merged_with_original_and_remains_revocable():
    book=volume("张三指出：“所谓‘家庭’只是讨论的起点。","仅限于本次调查。”")
    book.source.update(access="registered",scope="s",text_hash="test")
    records,_,_=compile_rows(book)
    rows=[named(book)]
    locs={}
    items=[]
    for page in book.pages:
        text=page.text
        anchor="anchor"+page.key
        items.append([page.key,page.number,0,len(text),anchor,digest(text),"input"])
        seg=dict(page_number=page.number,start=0,end=len(text),exact=text,validation="verified_text",
                 offset_unit="unicode_code_point")
        locs[anchor]=dict(anchor_id=anchor,work_id="w",edition_id="e",asset_id="a",
                          document_revision_id="rev",exact=text,segments=[seg],content_hash=digest([text]))
    info=dict(source=book.source,text_hash="test",expected=len(items))
    plan=dict(info=info,groups=[dict(id=digest([info,items]),rows=items)],source_complete=True)
    receipt=ep.compile_book(book,plan,rows,guard)
    def render(off):
        return PageProjection(receipt,rows,book,locs,guard,off)
    graph=links.review_graph(book,render,records,guard,guard)
    def build(off=()):
        return margin.supplement(book,graph,render([]),records,withdrawn=off)
    overlay=build()
    node,=overlay.collection(kind="context_supplement")
    assert node["omitted"]==len(book.pages[1].text) and len(node["extra"])==1
    assert node["extra"][0]["kind"]=="condition" and not node["speaker_verified"]
    assert node["missing"][0]["side"]=="after"
    assert book.verify(node["missing"][0]["ref"])==[book.pages[1].text]
    assert build([node["id"]]).nodes==graph.nodes
    for p in node["refs"]:
        assert set(build([p]).nodes)==set(overlay.nodes)-overlay.affected([p])
    assert build().nodes==overlay.nodes


def passages():
    from catalog.services.academic_reading import Volume
    original=volume("我们考察劳动分工与组织形式的联系。"+"其他内容。"*20+"这种联系仅限于组织形式与劳动分工相同的地区。",
                    rev="2"*32)
    book=Volume(dict(original.source,asset="1"*32),original.pages,[])
    plan,run,rows=next(family(book))
    lines=[logic.Passage("one" if i==0 else "two", 0, row, "论点" if not i else
             "限定" if i==len(rows)-1 else "语境", (), rows[i-1].proof if i else None,
             rows[i+1].proof if i+1<len(rows) else None) for i,row in enumerate(rows)]
    return book,lines


def reply(book,lines,**overrides):
    data=dict(问题="二者在什么情况下相关",甲意="比较组织形式",乙意="限制比较地区",甲据="1",乙据="1",
              关系="限制适用范围",方向="乙作用于甲",理由="限制了比较范围",待核="需查地区")
    req=logic.request(book,lines[0],lines[-1],"m")
    return logic.bind(book,lines[0],lines[-1],"m",answer(req,dict(data,**overrides)))


def test_links_are_only_suggestions_with_explicit_direction_and_both_sides():
    book,lines=passages()
    pair,=logic.candidates(book,lines,guard)
    assert pair["positions"]==[0,len(lines)-1] and pair["kind"]=="other_range"
    data=reply(book,lines)
    assert data["status"]=="candidate"
    a,b=data["nodes"]
    edge=data["edge"]
    assert edge["predicate"]=="qualifies" and edge["parents"]==[b["id"],a["id"]]
    assert edge["refs"]==[b["evidence"][0]["ref"]["id"],a["evidence"][0]["ref"]["id"]]
    view=logic.notebook(book,[data])
    assert len(view.notes)==3 and not view.graph.collection(kind="reading_lead")
    assert view.markdown(list(view.notes)).count("[[#^")==2
    for proof in view.proofs:
        assert not logic.notebook(book,[data],[proof]).graph.nodes
    assert len(logic.notebook(book,[data],[edge["id"]]).notes)==2
    assert logic.notebook(book,[data]).dependency_map()==view.dependency_map()


@pytest.mark.parametrize("args,status", [({"甲据":"无"},"no_source"),({"甲意":" "},"incomplete"),
                                      ({"方向":"无法判断"},"undecided"),({"关系":"无法判断"},"undecided")])
def test_unresolved_without_claims(args,status):
    book,lines=passages()
    result=reply(book,lines,**args)
    assert result["status"]==status and not logic.notebook(book,[result]).notes


def test_reject_fabricated_influence_stale_input_and_unavailable_source():
    book,lines=passages()
    for k,v in (("甲据","999"),("乙据",1),("关系","思想承继"),("甲意","a"*120)):
        with pytest.raises(ValueError,match="bad_field"):
            reply(book,lines,**{k:v})
    with pytest.raises(ValueError,match="wrong_pair"):
        logic.request(book,lines[-1],lines[0],"m")
    altered=volume(book.pages[0].text,rev="other")
    with pytest.raises(ValueError,match="evidence_changed"):
        logic.request(altered,lines[0],lines[-1],"m")
    with pytest.raises(ValueError,match="duplicate_sentence"):
        logic.candidates(book,[lines[0],lines[0]],guard)


def test_reversed_or_edited_claims_need_new_review():
    book,lines=passages()
    first=reply(book,lines)
    reverse=reply(book,lines,方向="甲作用于乙")
    assert first["edge"]["subject"]==reverse["edge"]["target"]
    assert first["edge"]["id"]!=reverse["edge"]["id"]
    first["edge"]["reason"]="changed"
    with pytest.raises(ValueError,match="changed_relation"):
        logic.notebook(book,[first])
    reverse["nodes"][0]["statement"]="later editor"
    with pytest.raises(ValueError,match="changed_node"):
        logic.notebook(book,[reverse])


def test_role_pass_can_resume_without_feeding_labels_to_second_read():
    book,lines=passages()
    plan,run,rows=next(family(book))
    run.update(kind="unassigned",parent=None,title=None)
    atlas=dict(snapshot=book.snapshot,plan=digest(plan),runs=[run])
    group,=seq.groups(atlas)
    (entry,lines1,packets),=seq.prepare(book,plan,atlas,group,"m",guard)
    assert rows==lines1 and len(packets)>1
    saved=dict(entry,unit=group["id"],atlas=digest(atlas),snapshot=book.snapshot)
    replies={}
    for lo,hi in packets:
        req=seq.cr.request(book,rows,lo,hi,"m")
        replies[req[0]]=answer(req,{k:"待补读" for k in req[2]["逐句"]})
    restored=list(logic.recover(book,plan,atlas,saved,"m",replies.__getitem__,guard))
    assert all(s.role=="待补读" for s in restored) and len(restored)==len(rows)
    req=logic.request(book,restored[0],restored[-1],"m")
    assert "待补读" not in str(req[2]) and restored[0].previous is restored[-1].following is None
    with pytest.raises(ValueError,match="stale_scope"):
        list(seq.prepare(book,plan,atlas,dict(group,slots=0),"m",guard))
    saved["requests"]=saved["requests"][:-1]
    with pytest.raises(ValueError,match="missing_packet"):
        list(logic.recover(book,plan,atlas,saved,"m",replies.__getitem__,guard))


def test_does_not_include_neighbour_across_a_page_without_text():
    book=volume("一个判断。", " ", "出现反例。")
    plan,run,rows=next(family(book))
    run.update(kind="unassigned",parent=None,title=None,gaps=[2])
    atlas=dict(snapshot=book.snapshot,plan=digest(plan),runs=[run])
    unit,=seq.groups(atlas)
    (row,_,packets),=seq.prepare(book,plan,atlas,unit,"m",guard)
    saved=dict(row,unit=unit["id"],atlas=digest(atlas),snapshot=book.snapshot)
    replies={}
    for a,b in packets:
        req=seq.cr.request(book,rows,a,b,"m")
        replies[req[0]]=answer(req,{"1":"论点"})
    first,last=list(logic.recover(book,plan,atlas,saved,"m",replies.__getitem__,guard))
    assert first.following is None and last.previous is None and unit["flags"]==["image_gap"]


def test_unresolved_fragments_can_reopen_a_question_but_never_confirm_a_link():
    from catalog.services.retrieval import chapter_questions as questions
    book,lines=passages()
    data=dict(问题="哪里提到了分析单位",甲意="甲",乙意="乙",甲据="1",乙据="无",
              关系="无法判断",方向="无法判断",理由="缺少分析单位",待核="需要补充对象")
    req=logic.request(book,lines[0],lines[-1],"m")
    row=questions.record(book,lines[0],lines[-1],"m",answer(req,data))
    assert row["places"]["乙"]["fragment"] is None
    def view(*off):
        return questions.notebook(book,[row],off)
    graph=view()
    assert len(graph.notes)==1 and not graph.graph.collection(kind="relation")
    md=graph.markdown(list(graph.notes))
    assert data["问题"] in md and data["待核"] in md and book.pages[0].text not in md
    for key in [*graph.proofs,book.pages[0].key,book.source["rev"],row["input"],row["answer"]]:
        assert not view(key).notes
    assert view().dependency_map()==graph.dependency_map()
    with pytest.raises(ValueError,match="changed_question"):
        questions.notebook(book,[dict(row,approval="accepted")])

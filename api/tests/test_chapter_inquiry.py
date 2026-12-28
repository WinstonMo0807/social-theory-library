from collections import Counter
from copy import deepcopy
from dataclasses import replace

import pytest

from catalog.services.retrieval import chapter_dialogue as logic, chapter_inquiry as ci
from catalog.services.retrieval.inquiry_locations import Locations
from .test_academic_reading import volume, guard, digest
from .test_continuous_reading import family, answer


def source():
    book = volume("到访情况有记录。村民说组织规模影响分","工，但是仅限本地。另见注释。"
                  "材料补充。此处组织规模并未改变分工。")
    _,run,rows = next(family(book))
    lines = [logic.Passage("unit",0,row,role,(),None,None) for row,role in
             zip(rows,["语境","引述","注释","材料","异议"],strict=True)]
    window = ci.Range(book,lines,guard)
    probe = ci.Probe("plan","raw","组织规模与分工有何关系？",(1,),(0,1,2),(4,),1,1,"held")
    response = answer(window.request(probe,"m"),
        dict(释义="有人提出分工与规模有关。",类别="理论命题",口吻="转述",发言="行动者",
             称谓="村民",范围="本地",待查="不同村庄能否比较",引据=[
                 dict(句="1",作用="依据",原字="组织规模影响分工",说明="陈述关系"),
                 dict(句="1",作用="限定",原字="仅限本地",说明="有地域条件"),
                 dict(句="2",作用="异议",原字="并未改变分工",说明="另有情况")]))
    return window,probe,response


def test_bound_clips_are_separate_from_parents_and_unknown_speaker():
    w,p,a = source()
    v = w.bind(p,"m",a)
    assert v["status"]=="candidate" and v["issues"]==[]
    assert w.book.verify(v["proofs"][0]["ref"])==["组织规模影响分","工"]
    assert w.book.verify(v["speaker"])==["村民"] and not v["speaker_verified"] and v["voice"]=="未明"
    assert v["proofs"][0]["parent"]==v["proofs"][1]["parent"]
    assert v["proofs"][2]["remote"] and not v["retrieval_eligible"] and not v["publication_eligible"]
    assert w.request(p,"m")[2]["拟问"]==p.question and "释义" not in w.request(p,"m")[2]


def test_graph_roles_and_independent_withdrawal():
    w,p,a = source()
    second = ci.Probe("other","answer","材料相关吗？",(3,),(3,),(),0,0,"empty")
    b = answer(w.request(second,"m"),dict(a["reply"],称谓="",引据=[
        dict(句="1",作用="依据",原字="材料",说明="供核实")]))
    def view(*keys):
        return w.project([(p,a),(second,b)],"m",guard,keys)
    original,(first,last) = view()
    relations = original.graph.collection(kind="relation")
    assert Counter(e["predicate"] for e in relations)=={"qualifies":1,"opposes":1,"supports":2}
    assert len(original.notes)==10 and not original.graph.collection(kind="reading_lead")
    claim = first["claim"]
    for k in [p.key,p.source,a["input"],digest(a),claim,*first["related"],original.notes[claim],
              w.lines[0].row.proof["id"],w.lines[-1].row.proof["id"],first["decision"]["speaker"]["id"]]:
        hidden,items = view(k)
        assert items==[last] and last["claim"] in hidden.notes and claim not in hidden.graph.nodes
    assert not view("rev")[1]
    assert not view(w.lines[1].row.proof["segments"][1]["page_id"])[1]
    assert view()[0].dependency_map()==original.dependency_map()


@pytest.mark.parametrize("fault,issue",[
    ("fabricated","unresolved_quote"),("overlap","overlap"),("name","speaker_not_unique"),
    ("foreign","outside_basis"),("missing","insufficient"),("empty","no_reason")])
def test_held_keeps_query_without_claim_or_graph(fault,issue):
    w,p,a = source()
    r = a["reply"]
    if fault=="fabricated":
        r["引据"][0]["原字"]="模型编造的内容"
    if fault=="overlap":
        r["引据"][1]["原字"]="影响分工"
    if fault=="name":
        r["称谓"]="译者"
    if fault=="foreign":
        r["引据"][2]["作用"]="依据"
    if fault=="missing":
        r["引据"]=[]
    if fault=="empty":
        r["引据"][0]["说明"]=""
    notes, (item,) = w.project([(p,a)],"m",guard)
    assert issue in item["decision"]["issues"] and not item["claim"] and not notes.graph.nodes
    assert item["probe"].question==p.question


def test_shared_phrase_is_one_navigation_clue():
    text = "社会结构与劳动分工"
    assert len(list(ci.lexical_groups(text,text+"。"+text)))==1
    assert len(list(ci.lexical_groups(text,"社会结构和劳动分工")))==2
    assert list(ci.lexical_groups("Groups groups", "GROUPS"))==[("groups",)]


def test_selection_handles_scope_and_prioritizes_review():
    w,p,a = source()
    assert w.select(p.question,p.nearby,guard)==([4],1,1)
    assert w.select("无关词",p.nearby,guard)==([],0,0)
    with pytest.raises(ValueError):
        ci.Range(w.book,w.lines[::-1],guard)
    for probe in [replace(p,nearby=(0,2)),replace(p,question="别的问题"),
                  replace(p,source="changed"),replace(p,outside=(0,)),replace(p,outside=(8,))]:
        with pytest.raises(ValueError):
            w.bind(probe,"m",a)
    with pytest.raises(ValueError):
        w.project([(p,a),(p,a)],"m",guard)
    with pytest.raises(ValueError):
        w.bind(p,"other",a)
    with pytest.raises(ValueError):
        w.bind(p,"m",dict(a,reply=dict(a["reply"],extra=True)))


def test_probes_rebuild_old_question_without_trusting_its_claim():
    w,_,_ = source()
    rows = [l.row for l in w.lines]
    roles = {l.row.proof["id"]:l.role for l in w.lines}
    run = dict(flags=[],gaps=[],group="unit",first=0,stop=999)
    n = len(rows)
    req = ci.focus.request(w.book,rows,0,n,"m")
    option = req[3]["properties"]["判断"]["enum"][0]
    raw = answer(req,dict(类型="理论命题",问题="原问题",释义="未经证实的陈述",姓名="",原词="",发言="未明",
                          判断=option,依据=["1"],限定=["1"],异议=[],待查=""))
    previous = ci.focus.bind(w.book,run,rows,0,n,"m",roles,raw)
    old = ci.focus.project(w.book,[previous])
    rec = dict(roles=["k"],graph=digest(old.dependency_map()),
               entries=[[0,n,req[0],digest(raw),digest(previous)]])
    saved = dict(run=run,snapshot=w.book.snapshot,route=digest([vars(x) for x in rows]),requests=["k"])
    probe, = w.probes(saved,rec,"m",lambda *args:raw,guard)
    assert probe.old_state=="held" and probe.question=="原问题"
    assert raw["reply"]["释义"] not in str(w.request(probe,"m")[2])
    bad = deepcopy(raw)
    bad["reply"]["问题"]="替换问题"
    with pytest.raises(ValueError):
        list(w.probes(saved,rec,"m",lambda *args:bad,guard))


def coded():
    raw,p,_ = source()
    w = ci.ClauseRange(raw.book,raw.lines,guard)
    req,table = w.encode(p,"m")
    assert len(table)==3 and "无" in req[3]["properties"]["主据"]["enum"]
    assert "3" not in req[3]["properties"]["主据"]["enum"]
    record = answer(req,dict(释义="有说法认为分工受组织规模影响。",类别="理论命题",口吻="转述",
                            发言="行动者",称谓="村民",范围="本地",待查="需要比较",说明="两处结论有差异。",
                            主据="1",补据="无",限定="2",异议="3",修正="无",例子="无"))
    return w,p,record


def test_new_protocol_does_not_reuse_truncated_or_free_form_answers():
    w,p,raw = coded()
    note = w.bind(p,"m",raw)
    assert note["status"]=="candidate" and note["bounded"]
    assert [p["role"] for p in note["proofs"]]==["supports","qualifies","opposes"]
    assert len(note["proofs"][0]["ref"]["segments"])==2
    graph, (entry,) = w.project([(p,raw)],"m",guard)
    assert len(graph.graph.collection(kind="relation"))==3
    assert graph.graph.nodes[entry["claim"]]["protocol"]==w.protocol
    with pytest.raises(ValueError):
        w.bind(p,"m",source()[2])
    for key,val in [("主据","3"),("补据","99"),("修正","1x")]:
        with pytest.raises(ValueError):
            w.bind(p,"m",dict(raw,reply=dict(raw["reply"],**{key:val})))
    raw["reply"]["限定"]="1"
    assert "overlap" in w.bind(p,"m",raw)["issues"]
    assert not w.project([(p,raw)],"m",guard)[0].graph.nodes


def test_same_sentence_or_same_excerpt_is_navigation_only():
    w,p,raw = coded()
    raw["reply"]["称谓"]="作者"
    assert w.bind(p,"m",raw)["status"]=="held"
    q = replace(p,key="q",source="s2",question="说法的条件是什么？")
    b = answer(w.request(q,"m"),dict(raw["reply"],主据="2",限定="无",异议="无"))
    raw["reply"]["限定"]="无"
    r = replace(p,key="r",source="s3",question="还有其他解释吗？")
    c = answer(w.request(r,"m"),dict(raw["reply"],异议="无"))
    def build(*off):
        return Locations(w,[(p,raw),(q,b),(r,c)],"m",guard,off)
    nav = build()
    h = raw["input"]
    assert nav.by_input[h]["generic"] and not nav.by_input[h]["frames"]
    assert set(nav.other_questions(h))=={b["input"],c["input"]}
    assert nav.other_questions(h,True)==[c["input"]]
    assert not nav.graph.collection(kind="relation")
    assert not nav.graph.collection(kind="wiki_block")
    assert not nav.graph.collection(kind="reading_lead")
    masked = build(q.key)
    assert masked.other_questions(h)==[c["input"]]
    with pytest.raises(ValueError,match="hidden"):
        masked.other_questions(b["input"])
    assert not build(w.lines[1].row.proof["segments"][-1]["page_id"]).sources
    assert not build("rev").by_input
    assert build().stamp==nav.stamp


def test_exact_speaker_construction_does_not_create_a_verified_speaker():
    w,p,raw = coded()
    nav = Locations(w,[(p,raw)],"m",guard)
    row = nav.by_input[raw["input"]]
    assert not row["generic"] and len(row["frames"])==1
    parts = row["frames"][0]["parts"]
    assert w.book.verify(parts["speaker"])==["村民"]
    assert w.book.verify(parts["reporting"])==["说"]
    assert not any(v["speaker_verified"] for v in nav.graph.nodes.values())
    off = Locations(w,[(p,raw)],"m",guard,[parts["reporting"]["id"]])
    assert not off.by_input and not off.sources

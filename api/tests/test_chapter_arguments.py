"""The two readings are a stability check, never two independent witnesses."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from catalog.services.research import chapter_arguments as ca
from .test_academic_reading import volume,guard,digest
from .test_continuous_reading import answer


def example():
    book = volume("公开表决使参与者更容易识别意见分歧。","她也描述过邻村。","这一结论仅适用于会上允许","不同意见的地方。")
    book = type(book)(dict(book.source,asset="1"*32,rev="2"*32),book.pages,[])
    refs = tuple(book.evidence([(i,0,len(p.text)) for i,p in block]) for block in
                 ([(1,book.pages[0])],[(2,book.pages[1])],[(3,book.pages[2]),(4,book.pages[3])]))
    context = frozenset(p["id"] for p in refs[:2])
    window = ca.Passage(book.snapshot,"grp",1,16,0,refs,("old","new","new"),context,("private-gloss",))
    return book,window


def read(book,w,reverse,role="限定",i=2):
    req = ca.request(book,w,"m",reverse)
    item = dict(句=ca.labels(w,reverse)[i],作用=role,原意="适用场景有限",发言="未明",
                理由="此处明示适用的边界")
    return answer(req,dict(问题="如何识别意见？",释义="有关公开表决的论点",发言="未明",范围="",
                           联系=[item] if role else [],待查="核实发言者。"))


def test_relabel_keeps_printed_order_and_only_sends_source():
    book,w = example()
    first,second = [ca.request(book,w,"m",v) for v in (False,True)]
    assert [row[1] for row in first[2]["原文"]]==[row[1] for row in second[2]["原文"]]
    assert set(ca.labels(w,False)).isdisjoint(ca.labels(w,True))
    assert first[0]!=second[0] and "private-gloss" not in str(first)
    assert first[2]["原文"][2][1]=="这一结论仅适用于会上允许不同意见的地方。"
    with pytest.raises(ValueError,match="wrong_reply"):
        ca.bind(book,w,"m",True,read(book,w,False))
    with pytest.raises(ValueError):
        ca.request(book,replace(w,refs=w.refs[::-1]),"m",False)
    with pytest.raises(ValueError):
        ca.request(book,replace(w,snapshot="old-edition"),"m",False)


def test_identical_positions_never_promote_a_theory_or_duplicate_a_witness():
    book,w = example()
    answers = [read(book,w,v) for v in (False,True)]
    notes,votes = ca.project(book,w,"m",answers)
    edge_a,edge_b = votes[2,"qualifies"]
    assert len(notes.proofs)==3 and not notes.graph.collection(kind="reading_lead")
    assert len(notes.graph.collection(kind="argument"))==2
    edge = notes.graph.nodes[edge_a]
    assert edge["refs"]==[w.refs[2]["id"],w.refs[0]["id"]]
    assert notes.graph.nodes[edge["subject"]]["statement"]=="适用场景有限"
    assert notes.graph.nodes[edge["target"]]["statement"]=="有关公开表决的论点"
    assert notes.notes[edge_a] in notes.markdown([*edge["parents"],edge_a])
    changed,left = ca.project(book,w,"m",answers,withdrawn=[edge_a])
    assert left=={(2,"qualifies"):[edge_b]} and notes.notes[edge_a] not in changed.graph.nodes
    assert all(node in changed.graph.nodes for node in edge["parents"])
    for ref in w.refs:
        changed,left = ca.project(book,w,"m",answers,withdrawn=[ref["id"]])
        assert not left and not changed.notes
    for key in [w.group,w.snapshot,"private-gloss","new","e",book.source["rev"],"4",answers[1]["input"],digest(answers[0])]:
        assert ca.project(book,w,"m",answers,withdrawn=[key]) is None
    summary = ca.summary(book,w,"m",answers)
    assert summary["links"]==[dict(index=2,predicate="qualifies",links=[edge_a,edge_b],
                                  outside=True,shared=False,other=True)]
    assert "表决" not in str(summary)


@pytest.mark.parametrize("other",["反证",None])
def test_different_roles_or_abstention_do_not_count_as_agreement(other):
    book,w = example()
    answers = [read(book,w,False),read(book,w,True,other)]
    _,votes = ca.project(book,w,"m",answers)
    assert all(len(v)==1 for v in votes.values())
    assert len(votes)==(2 if other else 1)


@pytest.mark.parametrize("fault",["self","forged","repeated","missing","unknown","empty"])
def test_rejects_false_or_unbound_claims(fault):
    book,w = example()
    a = read(book,w,False)
    link, = a["reply"]["联系"]
    if fault=="self":
        link["句"]=ca.labels(w,False)[0]
    if fault=="forged":
        link["句"]="81"
    if fault=="repeated":
        a["reply"]["联系"].append(link.copy())
    if fault=="missing":
        link["理由"]=" "
    if fault=="unknown":
        link["作用"]="思想影响"
    if fault=="empty":
        a["reply"]["释义"]=""
    with pytest.raises(ValueError):
        ca.bind(book,w,"m",False,a)


def test_stretch_never_bridges_a_hole_or_a_title():
    def row(i,tag=None,r=0,s=1):
        return [r,i,s,str(i),[],"论点",["已二读",tag] if tag else ["已二读"],[]]
    rows = [row(1),row(2),row(3),row(4),row(5,"目录"),row(6),row(7,"异常"),row(8),row(10),
            row(11,s=2),row(12,"题文"),row(13),row(14,r=2)]
    assert [[x[1] for x in g] for g in ca.stretch(rows,{"3"})]==[[1,2],[4],[6],[8],[10],[11],[13],[14]]


def test_review_requires_a_matching_register_and_two_receipts(monkeypatch):
    book,w = example()
    answers = [read(book,w,v) for v in (False,True)]
    entry = ca.summary(book,w,"m",answers)
    report = dict(version=ca.VERSION,scope={"source":"s"},register="i",model="m",
                  publication=False,academic_acceptance=None,books={"e":[entry]})
    head = dict(scope=report["scope"],register="i",state=ca.VERSION,checkpoint=digest(report))
    assert ca.available(head,head["scope"],"new",None) is None
    assert ca.available(head,{"source":"old"},"i",None) is None
    assert ca.available(head,head["scope"],"i",lambda _:report)==report
    def fetch(handle,stamp=None):
        if handle=="q":
            return {"model":"m"}
        row, = [r for r in answers if r["input"]==handle and digest(r)==stamp]
        return row
    monkeypatch.setattr(ca,"windows",lambda *args:[w])
    view = SimpleNamespace(book=book,entries={w.drafts[0]:dict(
        unit=dict(question="旧问题",statement="旧释义",scope="",suggested_voice="未明",revisit=[]),
        selected=[dict(role="supports",ref=w.refs[0],parent=w.refs[0])])},lines={})
    def render(query="",data=report):
        return list(ca.cards(view,{"queue":"q"},None,[],[],data,fetch,query,guard))
    card, = render()
    assert len(card["evidence"])==4 and "两次同处同作用" in card["text"]
    assert "旧释义" in card["text"] and "旧释义" not in str(ca.request(book,w,"m",False))
    assert render("不同意见")==[card] and not render("不存在的说法")
    wrong = deepcopy(report)
    wrong["books"]["e"][0]["links"][0]["predicate"]="opposes"
    with pytest.raises(ValueError,match="changed_links"):
        render(data=wrong)
    monkeypatch.setattr(ca,"windows",lambda *args:[])
    with pytest.raises(ValueError,match="replaced_passage"):
        render()


def test_new_passage_requires_prior_visible_support_and_new_context():
    book,w = example()
    records = [dict(id="old",context=list(w.refs[:2]),coverage=[dict(id=w.refs[0]["id"])]),
               dict(id="new",context=list(w.refs),coverage=[dict(id=r["id"]) for r in w.refs[1:]])]
    part = dict(edition="e",entry=dict(snapshot=book.snapshot,bindings=[["old"],["new"]]),
                summary=dict(counts=dict(first=3,second=3),groups=[dict(id="grp",runs=[1])]))
    rows = [[1,16+i,0,r["id"],ca.reading_passages.register.ranges(r),"论点",["已二读"],[]]
            for i,r in enumerate(w.refs)]
    uid, = w.drafts
    rows[0][7].append([uid,"supports","未明",w.refs[0]["id"]])
    index = dict(rows=rows,part=digest(part),state=ca.reading_passages.register.VERSION,
                 publication=False,academic_acceptance=None,snapshot=book.snapshot,edition="e")
    unit = dict(unit=dict(revisit=[],suggested_voice="未明"),
                selected=[dict(parent=w.refs[0],ref=w.refs[0],role="supports")])
    view = SimpleNamespace(book=book,entries={uid:unit})
    def passages(held=()):
        return list(ca.windows(view,part,index,records,held,guard))
    assert passages()==[w]
    assert not passages([w.refs[-1]["id"]])
    rows[1][6].append("异常")
    assert not passages()
    rows[1][6].remove("异常")
    view.entries.clear()
    assert not passages()
    view.entries[uid] = unit
    records[1]["id"] = "foreign"
    with pytest.raises(ValueError,match="wrong_records"):
        passages()


def test_do_not_attach_the_first_result_to_a_new_center():
    book,w = example()
    a = read(book,w,False)
    with pytest.raises(ValueError,match="wrong_reply"):
        ca.bind(book,replace(w,anchor=1),"m",False,a)
    truncated = ca.request(book,w,"m",False)
    with pytest.raises(ValueError,match="missing_repeat"):
        ca.project(book,w,"m",[a])
    blank = answer(truncated,dict(问题="",释义="",发言="未明",范围="",联系=[],待查="语境不足"))
    assert ca.bind(book,w,"m",False,blank)["status"]=="undecided"


def test_recover_both_labels_together_without_changing_the_source():
    book,w = example()
    first = [read(book,w,v) for v in range(2)]
    recovered = []
    for v,a in enumerate(first):
        old = ca.request(book,w,"m",v)
        new = ca.request(book,w,"m",v,limit=1200)
        assert old[1:4]==new[1:4] and old[0]!=new[0]
        recovered.append(answer(new,a["reply"]))
    assert ca.summary(book,w,"m",recovered,limit=1200)["limit"]==1200
    with pytest.raises(ValueError,match="wrong_reply"):
        ca.summary(book,w,"m",[first[0],recovered[1]],limit=1200)
    with pytest.raises(ValueError,match="wrong_reply"):
        ca.summary(book,w,"m",recovered)
    with pytest.raises(ValueError,match="unexpected_limit"):
        ca.request(book,w,"m",True,limit=1201)

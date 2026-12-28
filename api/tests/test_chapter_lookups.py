from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import chapter_lookups as look
from .test_academic_reading import guard,volume
from .test_continuous_reading import family,answer
from .test_ordered_compilation import oc,setup


def prepare(texts,headings=(),edition="e",work="w"):
    b,_,_,_=setup()
    raw=volume(*texts,headings=headings)
    book=type(raw)(dict(b.source,edition=edition,work=work,pages=len(texts),
                        revision="edition-"+edition,rev=b.source["rev"][:-1]+("3" if edition!="e" else "2")),
                   raw.pages,list(headings))
    runs=[]
    for plan,run,lines in family(book):
        group=next((h for h in headings if h["id"]==run["group"]),{})
        if group.get("length"):
            run["title"]=book.evidence([(group["page"],group["start"],group["start"]+group["length"])])
        runs.append(dict(run,empty=[],parent=group.get("parent"),kind=group.get("kind","unassigned")))
    atlas=dict(snapshot=book.snapshot,plan=digest(plan),edition=edition,runs=runs)
    jobs=look.rq.prepare(book,plan,atlas,look.rq.sequence.groups(atlas),"m",guard)
    return book,plan,atlas,jobs


def source(data,known=(),repeat=False):
    book,plan,atlas,queue=data
    rows=look.rq.reopen(*data,0,"m",guard)
    job=queue["runs"][0]["packets"][0]
    packet=oc.Packet(0,0,0,job["stop"],job["input"],digest("reply"),
                     tuple((r.proof["id"],"论点") for r in rows[:job["stop"]]))
    _,_,_,template=setup()
    item=dict(template,问题="为何存在假定机制？",释义="此处仅说明假定机制。",依据=["1"],限定=[],举例=[])
    items=[item,dict(item,问题="同一资料能否另解？")] if repeat else [item]
    req=oc.request(book,rows,0,1,"m")
    record=oc.bind(book,rows,packet,0,1,"m",answer(req,dict(判断=items,待查="")))
    notebook=oc.project(book,[record])
    return look.Index(look.origins(book,atlas,queue,[record],notebook),known)


def lookup(data,index):
    report=look.scan(*data,index,guard)
    return report,list(look.rebound(*data,index,report,guard))


def test_remote_matches_respect_sections_and_gaps_without_borrowing_a_speaker():
    hs=(dict(id="main",order=1,page=1,start=0,kind="chapter"),
        dict(id="sub",order=2,page=3,start=0,kind="section",parent="main"),
        dict(id="new",order=3,page=4,start=0,kind="chapter"))
    data=prepare(["家庭劳作需要协作。所谓家庭劳作，材料未明。"+"间隔。"*11+"所谓家庭",
                  "劳作，须另查。","所谓家庭劳作，各处不同。","所谓家庭劳作，有待研究。"],hs)
    index=source(data,repeat=True)
    saved,pairs=lookup(data,index)
    results=[(n,p) for n,p in pairs if n["cue"]=="definition"]
    assert len(results)==6 and {n["direction"] for n,p in results}=={"later","section","chapter"}
    src=data[0]
    n,points=results[0]
    assert src.verify(points["other"])==["家庭","劳作"] and "after" not in points
    assert src.verify(points["word"])==["家庭劳作"] and src.verify(points["signal"])==["所谓"]
    assert not n["speaker_verified"] and not n["retrieval_eligible"] and not n["publication_eligible"]
    net=look.graph(index,src,pairs)
    assert {v["origin"] for v in net.backlinks(n["target"]) if v.get("cue")=="definition"}==index.origins.keys()
    assert n["id"] in net.affected([n["target"]])
    original=index.origins[n["origin"]]
    for dep in [n["target"],n["source_record"],src.pages[1].key,src.source["rev"],n["parents"][0],
                original.record["source"]["response"],n["group"],points["signal"]["id"]]:
        assert n["id"] not in look.graph(index,src,pairs,withdrawn=[dep]).nodes
    off=look.graph(index,src,pairs,withdrawn=[n["origin"]])
    assert {r["origin"] for r in off.backlinks(n["target"]) if r.get("cue")=="definition"}==(
        index.origins.keys()-{n["origin"]})
    assert n["id"] in look.graph(index,src,pairs).nodes
    assert all("before" not in p for n,p in results if n["direction"]=="section")


def test_same_book_edition_and_another_work_do_not_inherit_argument_or_scope():
    index=source(prepare(["家庭劳作。"]))
    for work,kind in [("w","edition"),("z","across")]:
        other=prepare(["所谓假定机制。所谓家庭劳作。"],edition="f",work=work)
        data,pairs=lookup(other,index)
        (node,refs),=pairs
        assert node["direction"]==kind and node["meaning"]=="unverified"
        assert other[0].verify(refs["line"])==["所谓家庭劳作。"]
        assert list(look.rebound(*other,look.Index([],[]),data,guard))==[]
        assert not look.graph(index,other[0],pairs,withdrawn=["f"]).nodes
        assert node["id"] not in look.graph(index,other[0],pairs,withdrawn=["e"]).nodes
    assert not lookup(prepare(["所谓假定机制。"],edition="f"),index)[1]


@pytest.mark.parametrize("field,value",[
    ("location","chapter"),("context",[]),("span",[0,0,1]),("listed",True),("cue",[1,2]),("n",-1)])
def test_reject_rebound_route_before_emitting(field,value):
    index=source(prepare(["家庭劳作。"]))
    other=prepare(["所谓家庭劳作。"],edition="f",work="other")
    data,_=lookup(other,index)
    altered=deepcopy(data)
    altered["by_origin"]["e"][0][field]=value
    with pytest.raises(ValueError):
        list(look.rebound(*other,index,altered,guard))


def test_verified_short_word_and_no_substring_inside_an_english_word():
    other=prepare(["所谓权威。A worker is defined as a member."],edition="f")
    data=prepare(["权威源自组织。"])
    assert lookup(other,source(data))[1]==[]
    known=[dict(term="权威",kind="concept",trust="verified")]
    assert lookup(other,source(data,known))[1][0][0]["listed"]
    assert not lookup(other,source(prepare(["work."]),[dict(term="work",kind="concept",trust="verified")]))[1]
    assert not lookup(other,source(data,[dict(known[0],trust="candidate")]))[1]


def test_verified_heading_cannot_nominate_a_word_or_a_marker_but_keeps_the_body():
    title=dict(id="top",page=1,start=0,order=1,kind="chapter",length=4)
    origins=prepare(["家庭劳作集体行动。"],[title])
    index=source(origins)
    assert not index.find("家庭劳作") and index.find("集体行动")
    assert not lookup(prepare(["所谓规则集体行动。"],[title],"f","other"),index)[1]
    assert not lookup(prepare(["集体行动所谓另有其事。"],[title],"f","other"),index)[1]
    other=prepare(["所谓规则所谓集体行动。"],[title],"f","other")
    report,pairs=lookup(other,index)
    (node,refs),=pairs
    assert node["cue"]=="definition" and report["by_origin"]["e"][0]["cue"]==[4,6]
    assert refs["word"]["segments"][0]["start"]==4
    assert refs["other"]["segments"][0]["start"]==6
    assert other[0].verify(refs["signal"])==["所谓"]

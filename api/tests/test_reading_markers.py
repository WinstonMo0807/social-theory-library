from copy import deepcopy
import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import reading_markers as markers
from .test_ordered_compilation import setup,bind
from .test_continuous_reading import answer


def test_same_paragraph_is_read_once_and_proximity_is_not_attribution():
    book,rows,packet,one = setup()
    two = dict(one,释义="另有原因。",语气="不确定",限定=[],举例=[])
    r = bind(book,rows,packet,one,two)
    single = bind(book,rows,packet,one)
    old = deepcopy(r)
    req,refs,_ = markers.prepare(book,r)
    assert req==markers.prepare(book,single)[0]
    assert set(req[2])=={"前文","正文","后文"} and req[2]["正文"]==["".join(book.verify(ref)) for ref in refs]
    response = answer(req,dict(发言处=["传闻"],限定处=["只有档案齐备","村落没有","只有档案齐备"]))
    data = markers.bind(book,r,response)
    assert data["issues"]==[["speech","absent"],["condition","duplicate"]]
    assert len(data["markers"])==2 and len(data["proximity"])==2
    cross, = [v["ref"] for v in data["markers"].values() if len(v["ref"]["segments"])>1]
    assert book.verify(cross)==["村落没","有"]
    first,second = [data["proximity"][e["unit"]["id"]] for e in r["entries"]]
    assert {x[2] for x in first}=={"same_sentence","overlap"}
    assert {x[2] for x in second}=={"same_sentence"}
    assert not any(data[k] for k in ("publication_eligible","retrieval_eligible","speaker_verified"))
    assert r==old
    for k in [r["id"],req[0],digest(response),data["id"],*data["markers"],cross["id"],
              cross["segments"][-1]["page_id"],r["entries"][0]["unit"]["id"],book.snapshot]:
        with pytest.raises(ValueError):
            markers.bind(book,r,response,withdrawn=[k])


def test_ambiguous_and_neighbor_are_not_turned_into_anchors():
    b,rows,p,one = setup()
    r = bind(b,rows,p,one)
    req,refs,_ = markers.prepare(b,r)
    assert markers.locate(b,refs,req[2],"档案")==("multiple",None)
    assert markers.locate(b,refs,dict(前文="某某说",后文=""),"某某")==("neighbour",None)
    assert markers.locate(b,refs,req[2],"只有 档案齐备")==("layout_difference",None)
    for word in ("",True,33,"a"*97):
        with pytest.raises(ValueError):
            markers.bind(b,r,answer(req,dict(发言处=[word],限定处=[])))
    with pytest.raises(ValueError):
        markers.bind(b,r,dict(answer(req,dict(发言处=[],限定处=[])),model="another"))
    altered = deepcopy(r)
    entry = altered["entries"][0]
    entry["unit"]["owner"] = "private"
    for node in (entry["unit"],altered):
        node["id"] = digest({k:v for k,v in node.items() if k!="id"})
    with pytest.raises(ValueError):
        markers.prepare(b,altered)


def test_real_neighbour_excluded_even_if_exact_text():
    from .test_context_reread import scenario
    b,rows,r = scenario()
    req,refs,_ = markers.prepare(b,r)
    prev = req[2]["前文"]
    assert prev and len(refs)==1
    needle = next(prev[i:i+6] for i in range(len(prev)-5) if prev[i:i+6] not in req[2]["正文"][0])
    report = markers.bind(b,r,answer(req,dict(发言处=[needle],限定处=[])))
    assert report["issues"]==[["speech","neighbour"]] and not report["markers"]

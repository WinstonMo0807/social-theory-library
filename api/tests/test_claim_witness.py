from copy import deepcopy

import pytest

from catalog.services.retrieval import claim_witness as w
from .test_academic_reading import volume
from .test_continuous_reading import answer
from .test_ordered_review import sample


def examine(book, record, entry, **kw):
    req,_=w.prepare(book,record,entry,"m")
    fields=dict(关键分句="才能比较收入。",发言原词="",限定原词="档案齐备",发言身份="未明",判读="原意相符")
    return answer(req,dict(fields,**kw))


def test_hidden_labels_and_whole_sentence():
    b,r,e=sample()
    request,parts=w.prepare(b,r,e,"m")
    b2,r2,e2=sample(发言="行动者",范围="隐去",问题="不可见",语气="否定",依据=["3"],限定=[],举例=[])
    assert w.prepare(b2,r2,e2,"m")[0]==request
    assert list(request[2])==["前文","正文","后文","待查说法"]
    assert request[2]["正文"]==["".join(b.verify(v[1])) for v in parts.values()]
    result=w.bind(b,r,e,"m",examine(b,r,e))
    assert b.verify(result["positions"]["scope"])==["档案齐备"]
    assert b.verify(result["positions"]["sentence"])==["只有档案齐备，才能比较收入。"]
    assert result["positions"]["clause"]==parts["2"][1]
    assert result["approval"]=="unreviewed" and all(not result[k] for k in
           ("publication_eligible","speaker_verified","retrieval_eligible"))


def test_role_and_word_are_different_checks():
    b,r,e=sample()
    raw=examine(b,r,e,发言原词="从未提过的人",发言身份="被引学者",限定原词="人口外流",判读="部分相符")
    result=w.bind(b,r,e,"m",raw)
    assert result["states"]==dict(actor="absent",scope="elsewhere",clause="unique")
    assert result["flags"]==["missing_actor","missing_scope"]
    assert result["positions"].keys()=={"clause","sentence"}


def test_cross_page_and_withdrawal():
    b,r,e=sample()
    original=deepcopy((r,e))
    raw=examine(b,r,e,关键分句="部分村落没有档案。",限定原词="没有档")
    result=w.bind(b,r,e,"m",raw)
    assert b.verify(result["positions"]["scope"])==["没","有档"]
    for dep in [result["id"],*result["dependencies"]]:
        assert w.bind(b,r,e,"m",raw,[dep]) is None
    assert w.bind(b,r,e,"m",raw,["unrelated"])==result
    assert (r,e)==original


def test_duplicate_text_is_not_the_first_occurrence():
    b=volume("陈某说。陈某说。")
    refs=[b.evidence([(1,i,i+4)]) for i in (0,4)]
    parts={n:(n,r,r) for n,r in enumerate(refs)}
    fields=dict(关键分句="陈某说。",发言原词="陈某",限定原词="",发言身份="行动者",判读="原意相符")
    places,states,flags=w.locate(b,parts,fields)
    assert places=={} and states==dict(actor="multiple",clause="multiple",scope="empty")
    assert {"inconsistent","ambiguous_clause","missing_actor"}<=set(flags)


def test_spacing_is_not_a_verbatim_match():
    b=volume("江 先生说。")
    ref=b.evidence([(1,0,6)])
    fields=dict(关键分句="江 先生说。",发言原词="江先生",限定原词="",发言身份="行动者",判读="原意相符")
    places,states,_=w.locate(b,{"1":("1",ref,ref)},fields)
    assert "actor" not in places and states["actor"]=="layout_difference"


def test_declines_irrelevant_passage():
    b,r,e=sample()
    raw=examine(b,r,e,关键分句=w.NONE,限定原词="",判读="依据不足")
    result=w.bind(b,r,e,"m",raw)
    assert not result["positions"] and not result["flags"]
    raw["reply"]["判读"]="原意相符"
    assert "inconsistent" in w.bind(b,r,e,"m",raw)["flags"]


@pytest.mark.parametrize("bad",[dict(关键分句="1"),dict(发言原词="x"*39),dict(发言身份=None),dict(额外判断="")])
def test_bad_schema(bad):
    b,r,e=sample()
    with pytest.raises(ValueError):
        w.bind(b,r,e,"m",examine(b,r,e,**bad))


def test_changed_source_and_wrong_reply():
    b,r,e=sample()
    raw=examine(b,r,e)
    with pytest.raises(ValueError):
        w.bind(b,r,e,"m",dict(raw,request="changed"))
    r["context"][0]["segments"][0]["start"]+=1
    with pytest.raises(ValueError):
        w.bind(b,r,e,"m",raw)

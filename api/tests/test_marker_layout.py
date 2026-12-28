from copy import deepcopy
import pytest
from catalog.services.research import marker_layout as layout,reading_markers as marks
from .test_ordered_compilation import setup,bind
from .test_continuous_reading import answer


@pytest.mark.parametrize("a,b",[
    ("机 会","机会"),("村\n庄","村庄"),("集体","集　体"),("乡  村","乡 村")])
def test_manual_candidate_between_chinese_characters(a,b):
    assert layout.permitted(a,b)


@pytest.mark.parametrize("a,b",[
    ("in justice","injustice"),("20 03","2003"),("不， 可以","不，可以"),
    ("村\n\n庄","村庄"),("第一章 ","第一章"),("有 条件","无条件"),
    ("要\u00a0求","要求"),("关系","关系"),("村\u200b庄","村庄")])
def test_other_boundaries_not_repaired(a,b):
    assert not layout.permitted(a,b)


def test_original_only_never_rewrites_or_certifies_the_proposed_quote():
    b,rows,p,unit = setup()
    record = bind(b,rows,p,unit)
    req = marks.prepare(b,record)[0]
    response = answer(req,dict(发言处=[],限定处=["村 落没有","村落没有档 案。","档 案","仅有档案"]))
    snapshot = deepcopy(response)
    strict = marks.bind(b,record,response)
    assert not strict["markers"]
    hints = layout.hints(b,record,response)
    assert response==snapshot and len(hints["hints"])==2 and hints["original"]==strict["id"]
    assert not hints["retrieval_eligible"] and not hints["publication_eligible"]
    for k,item in hints["hints"].items():
        assert len(item["ref"]["segments"])==2 and " " not in "".join(b.verify(item["ref"]))
        for revoked in (item["ref"]["id"],k,hints["id"],strict["id"]):
            with pytest.raises(ValueError):
                layout.hints(b,record,response,withdrawn=[revoked])

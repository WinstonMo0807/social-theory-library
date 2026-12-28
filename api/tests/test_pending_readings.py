from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from .test_repeat_review import sample, oc


@pytest.fixture
def menu(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("evals/weknora", "apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/folder))
    import repeat_desk
    return repeat_desk


@pytest.mark.parametrize("mode,label",[("same","同栏重复编号"),("other","一处多用")])
def test_full_record_preserves_distinct_roles_and_keeps_one_anchor_per_code(menu,mode,label):
    book,record,packet,rows,model,answer = sample(mode)
    old = deepcopy(record)
    raw = oc.cr.rv.reply(oc.request(book,rows,0,len(rows),model),model,answer)
    _,parts = oc.clauses.sections(book,rows)
    args = book,record,raw,rows,parts
    block = menu.pending_card(*args,"")
    assert label in block["text"] and "依据　1、1、1" in block["text"]
    assert block==menu.pending_card(*args,label)
    assert all(book.verify(ref) for ref,_ in block["evidence"])
    assert sum("选段 1 " in title for _,title in block["evidence"])==1
    assert not menu.pending_card(*args,"未出现的提示语")
    assert record==old and not record["entries"]
    with pytest.raises(ValueError,match="different_packet"):
        menu.pending_card(book,record,dict(raw,待查="被替换"),rows,parts,"")


@pytest.mark.parametrize("empty,expected",[("问题","缺问题"),("释义","缺释义"),("依据","缺依据")])
def test_missing_question_is_not_reported_as_missing_evidence(menu,empty,expected):
    item = dict(问题="问题",释义="释义",依据=["1"])
    item[empty]=[] if empty=="依据" else " "
    assert menu.reason(item,"missing_basis")==expected


def test_shared_text_is_not_a_single_interpretation(menu):
    from books.held_roles import overlaps
    def entry(uid,stance,role):
        unit = dict(id=uid, question="相同",statement="同一表述",scope="家庭",kind="判断",
                    suggested_voice="待定",stance=stance)
        return dict(unit=unit,selected=[dict(role=role,ref=dict(id="source"))])
    view=SimpleNamespace(entries={"a":entry("a","肯定","supports"),"b":entry("b","否定","supports"),
                                  "c":entry("c","限定","qualifies")})
    same, new=overlaps(view,{"a"})
    assert same["unique"]==2 and same["groups"]==1 and same["stance_mixed"]==1
    assert same["statement_distinct"]==1 and new["drafts"]==2 and new["readings"]==2

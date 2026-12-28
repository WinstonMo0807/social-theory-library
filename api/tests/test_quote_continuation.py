from collections import Counter
from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import quote_continuation as qc
from .test_academic_reading import guard, volume
from .test_attribution_scope import vocabulary
from .test_continuous_reading import family


def source(book, width=32):
    forms = vocabulary()
    runs, records = [], []
    for i,(plan,run,lines) in enumerate(family(book,width)):
        runs.append(run)
        for row in qc.intervals(book,plan,run,lines,guard,Counter()):
            node,_ = qc.read(book,row,forms)
            records.append(dict(row,run=i,uid=node["id"]))
    atlas = dict(snapshot=book.snapshot,edition=book.source["edition"],runs=runs)
    table = dict(lexicon=forms.lexicon,version=qc.VERSION,atlas=digest(atlas),
                 snapshot=book.snapshot,rows=records)
    return book,atlas,table,forms,guard


def test_exact_quote_second_sentence_and_separate_response():
    book = volume("梁蕊对梁瑾说：“组织边界并不稳定。","仅限于档案保存时期，才能观察其变化。”","但梁瑾质疑这种解释。")
    params = source(book)
    item, = qc.selected(*params,actor="梁蕊",query="档案保存")
    node,fields = item
    assert qc.value(book,fields["actor"]) == "梁蕊"
    assert qc.value(book,fields["recipient"]) == "梁瑾"
    assert qc.value(book,fields["condition"]) == "仅限于"
    assert "质疑" in qc.value(book,fields["after"])
    assert "质疑" not in qc.value(book,fields["passage"])
    assert not list(qc.selected(*params,actor="梁瑾",query="档案保存"))
    assert not list(qc.selected(*params,actor="梁蕊",query="质疑"))
    assert list(qc.selected(*params,clip=book.evidence([(2,3,5)]))) == [item]
    assert not list(qc.selected(*params,clip=fields["after"]))
    assert not list(qc.selected(*params,clip=fields["before"]))
    assert not node["speaker_verified"]
    assert not node["publication_eligible"] and not node["retrieval_eligible"]


@pytest.mark.parametrize("lead",["梁蕊从未说：","如果梁蕊指出：","梁蕊提及此事。","谢明写道：","受访者甲提到梁蕊。"])
def test_nearby_denied_ambiguous_and_hypothetical_are_not_speakers(lead):
    book = volume(lead+"“档案有两种。原有分类有待商榷。”")
    params = source(book)
    (node,_), = qc.selected(*params,query="商榷")
    assert not node["actor_searchable"]
    assert not list(qc.selected(*params,actor="梁蕊"))


def test_nested_report_is_visible_but_does_not_bind_inner_words_to_outer_actor():
    book = volume("梁蕊指出：“这个词值得考察。梁瑾说过‘分类变化很大。原来的定义已经过时。’需要重读。”")
    params = source(book)
    scoped = list(qc.selected(*params,query="过时"))
    assert len(scoped)==2
    assert all("nested" in n["flags"] and not n["actor_searchable"] for n,f in scoped)
    assert not list(qc.selected(*params,actor="梁蕊",query="过时"))


def test_gaps_headings_broken_marks_and_single_sentences():
    for book in (volume("梁蕊说：“开端。","","结论。”"),
                 volume("梁蕊说：“开端。","结论。”",headings=[dict(id="h",order=1,page=2,start=0)]),
                 volume("梁蕊说：“开端。结论。"),volume("梁蕊说：“单句。”")):
        assert not list(qc.selected(*source(book)))


def test_independent_context_withdrawal_restoration_and_rechunking():
    book = volume("梁蕊说：“任用办法有变。按期重选。”","梁瑾认为这是转折。","梁瑾说：“先核对账册。再查地方志。”")
    params = source(book)
    rows = list(qc.selected(*params))
    assert len(rows)==2
    one,two = [n["id"] for n,f in rows]
    assert rows==list(qc.selected(*source(book,140)))
    graph=qc.graph(book,rows)
    assert len(graph.nodes)==4
    for remove in [one,rows[0][1]["verb"]["id"],rows[0][1]["after"]["id"],book.pages[0].key]:
        left=qc.graph(book,rows,[remove])
        assert len(left.nodes)==2 and one not in left.nodes and two in left.nodes
    assert not qc.graph(book,rows,[book.source["revision"]]).nodes
    assert graph.nodes==qc.graph(book,rows).nodes
    bad=deepcopy(rows)
    bad[0][1]["passage"]=rows[1][1]["passage"]
    with pytest.raises(ValueError):
        qc.graph(book,bad)


def test_refuse_changed_positions_and_gapped_clips():
    book=volume("梁蕊指出：“原有记载不够。还需核对其他材料。”")
    args=source(book)
    for key,v in [("uid","stale"),("stop",[1,8]),("run",3),("start",[1,0])]:
        broken=deepcopy(args[2])
        broken["rows"][0][key]=v
        with pytest.raises(ValueError):
            list(qc.selected(book,args[1],broken,*args[3:]))
    with pytest.raises(ValueError):
        list(qc.selected(*args,clip=book.evidence([(1,7,8),(1,12,14)])))
    with pytest.raises(ValueError):
        list(qc.selected(volume(book.pages[0].text,rev="changed"),*args[1:]))

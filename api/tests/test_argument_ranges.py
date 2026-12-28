from copy import deepcopy
from types import SimpleNamespace

import pytest

from catalog.services.retrieval import argument_paths as paths,argument_ranges as ar,reading_queue as rq
from .test_academic_reading import digest,guard,volume
from .test_attribution_scope import vocabulary
from .test_continuous_reading import family,answer
from .test_ordered_compilation import setup,bind,oc


@pytest.mark.parametrize("sentence,kinds",[
    ("只有规则公开，代表才能监督决议。",["condition"]),
    ("这并非互惠，而是法定义务。",["distinction"]),
    ("除例行祭典以外，另有酬谢。",["exception"]),
    ("We now revise our account. This does not necessarily imply consent.",["revision","inference"]),
    ("This applies only to elected offices, except when delegated.",["restriction","exception"]),
    ("Not only villages but also municipal councils.",[]),
    ("Not commerce, but rather patronage.",["distinction"]),
    ("只有当时的文件。后来才有解释。",[]),
    ("从这里并不能推断共同利益。",["inference"]),
])
def test_wording_with_no_logical_inference(sentence,kinds):
    assert [x["kind"] for x in ar.parse(sentence)]==kinds


def inputs(book):
    plan,run,rows=next(family(book))
    run.update(kind="unassigned",empty=[])
    atlas=dict(snapshot=book.snapshot,plan=digest(plan),edition=book.source["edition"],runs=[run])
    queue=rq.prepare(book,plan,atlas,rq.sequence.groups(atlas),"m",guard)
    forms=vocabulary()
    turns=ar.speech.build(book,plan,atlas,queue,forms,guard)
    table=ar.build(book,plan,atlas,queue,turns,forms,guard)
    ar.verify(book,atlas,turns,forms,table)
    return book,plan,atlas,queue,turns,forms,table


def test_cross_page_exact_limitation_and_guard():
    b,_,atlas,_,turns,forms,table=inputs(volume("梁蕊说：“只有选举","规则公开，代表才能监督决议。”","研究不限于此。"))
    first,last=table["rows"]
    ref,frames,speakers=ar.resolve(b,atlas,turns,forms,first)
    node,fields=frames[0]
    assert b.verify(fields["left"])==["选举","规则公开"]
    assert b.verify(fields["link"])==["才能"]
    assert speakers and not node["speaker_verified"] and node["meaning"]=="unverified"
    assert "prior_negation" in ar.resolve(b,atlas,turns,forms,last)[1][0][0]["flags"]
    wrong=deepcopy(first)
    wrong[7][0]=digest(None)
    with pytest.raises(ValueError):
        ar.resolve(b,atlas,turns,forms,wrong)
    with pytest.raises(ValueError):
        ar.verify(b,atlas,dict(turns,rows=[]),forms,table)


def test_boundary_at_interrupted_source():
    lines=[SimpleNamespace(stream=s) for s in [0,0,1,1,1,2]]
    assert paths.positions(lines,3,4,10)==(2,5)
    assert paths.positions(lines,1,2,0)==(1,2)
    with pytest.raises(ValueError):
        paths.positions(lines,1,3,1)
    with pytest.raises(ValueError):
        paths.positions(lines,1,2,True)


def test_record_membership_and_withdrawal():
    b,rows,p,proposal=setup()
    record=bind(b,rows,p,proposal)
    view=oc.project(b,[record])
    params=inputs(b)
    item,=paths.find(*params,[record],view,guard)
    node=item.node
    assert not node["retrieval_eligible"] and not node["publication_eligible"] and node["distance"]==0
    parent=item.source["id"]
    graph=paths.graph(b,view,[item])
    assert node["id"] in graph.affected([parent])
    assert node["id"] not in paths.graph(b,view,[item],withdrawn=[parent]).nodes
    assert not paths.graph(b,view,[item],withdrawn=[b.source["edition"]]).nodes
    assert parent in paths.graph(b,view,[item],withdrawn=node["signals"]).nodes
    changed=deepcopy(record)
    changed["start"]=1
    changed["id"]=digest({k:v for k,v in changed.items() if k!="id"})
    with pytest.raises(ValueError):
        list(paths.find(*params,[changed],view,guard))


def test_shared_word_must_be_in_the_original_support():
    b=volume("尚未达到任职条件。","任职条件只适用于前一时期。")
    left=b.evidence([(1,0,9)])
    right=b.evidence([(2,0,13)])
    entry=dict(question="任职条件",statement="前一时期",evidence=[dict(role="qualifies",ref=left)])
    assert not paths.excerpt(b,entry,right)
    entry["evidence"][0]["role"]="supports"
    words=paths.excerpt(b,entry,right)
    assert b.verify(words["from_word"])==b.verify(words["other_word"])==["任职条件"]


def test_neighbor_is_a_separate_question_not_a_new_answer():
    base,_,_,template=setup()
    raw=volume("限制仅适用于成员。这里另有说明。请参照附录。选举以秘密投票进行。其间有两次调整。"
               "投票仍在继续。但这不意味着代表同意。")
    b=type(raw)(dict(base.source,pages=1),raw.pages,[])
    params=inputs(b)
    _,_,rows=next(family(b))
    assert len(rows)==7
    job,=params[3]["runs"][0]["packets"]
    packet=oc.Packet(0,0,0,len(rows),job["input"],digest("old"),tuple((x.proof["id"],"论点") for x in rows))
    unit=dict(template,问题="如何投票？",释义="选举采用秘密投票。",范围="",依据=["1"],限定=[],举例=[])
    req=oc.request(b,rows,3,4,"m")
    record=oc.bind(b,rows,packet,3,4,"m",answer(req,dict(判断=[unit],待查="")))
    view=oc.project(b,[record])
    assert not list(paths.find(*params,[record],view,guard,radius=1))
    prev,later=paths.find(*params,[record],view,guard,radius=3)
    assert [item.node["distance"] for item in [prev,later]]==[-3,3]
    assert prev.node["bridge"]==[x.proof["id"] for x in rows[:4]]
    assert later.node["bridge"]==[x.proof["id"] for x in rows[3:]]
    assert later.node["discourse_pointer"] and not later.node["shared"]
    assert [p["ref"] for p in later.source["evidence"] if p["role"]=="supports"]==[rows[3].proof]
    assert [p["ref"] for p in later.source["evidence"] if p["role"]=="context"]==[rows[2].proof,rows[4].proof]
    removed=paths.graph(b,view,[prev,later],withdrawn=[rows[2].proof["id"]])
    assert not {prev.node["id"],later.node["id"],later.source["id"]} & removed.nodes.keys()
    kept=paths.graph(b,view,[prev,later],withdrawn=[rows[1].proof["id"]])
    assert prev.node["id"] not in kept.nodes and later.node["id"] in kept.nodes
    assert later.source["id"] in kept.nodes
    with pytest.raises(ValueError):
        list(paths.find(*params,[record],oc.project(b,[record],[later.source["id"]]),guard))

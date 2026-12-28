from copy import deepcopy

import pytest

from catalog.services.academic_links import MentionIndex
from catalog.services.academic_reading import digest
from catalog.services.retrieval import chapter_threads as ct
from .test_academic_reading import guard
from .test_chapter_lookups import prepare
from .test_continuous_reading import answer
from .test_ordered_compilation import setup

oc=ct.oc


def setup_chapter():
    headings=[dict(id="chapter",page=1,start=0,order=1,length=4,kind="chapter"),
              dict(id="child",page=3,start=0,order=2,length=3,kind="section",parent="chapter"),
              dict(id="other",page=4,start=0,order=3,length=3,kind="chapter")]
    book,plan,atlas,queue=prepare(["劳动分工。研究家庭","劳作如何分工？家庭劳作需要长期协作。",
        "第一节。只有家庭劳作公开，代表才能监督分工。受访者说：“各户不同。”",
        "第二章。家庭劳作并非劳动分工，而是另一个问题。"],headings)
    packets={}
    ledger=dict(queue=digest(queue),runs=[],replies={})
    records=[]
    for r,job in enumerate(queue["runs"]):
        lines=ct.rq.reopen(book,plan,atlas,queue,r,"m",guard)
        ledger["runs"].append(dict(counts=dict(complete_runs=1)))
        for i,p in enumerate(job["packets"]):
            req=oc.cr.request(book,lines,p["start"],p["stop"],"m")
            codes={str(n+1):("语境" if j==0 else "论点")
                   for n,j in enumerate(range(p["start"],p["stop"]))}
            result=answer(req,codes)
            packets[p["input"]]=result
            stamp=digest(result)
            ledger["replies"][p["input"]]=stamp
            if r or i:
                continue
            labels=oc.cr.bind(book,lines,p["start"],p["stop"],"m",result)
            packet=oc.Packet(0,0,0,p["stop"],p["input"],stamp,tuple(map(tuple,labels)))
            _,_,_,template=setup()
            item=dict(template,问题="机器拟问劳动分工",释义="同一材料两种理解",依据=["1"],限定=[],举例=[])
            data=dict(判断=[item,dict(item,问题="另一种研究问题")],待查="")
            req=oc.request(book,lines,2,3,"m")
            records.append(oc.bind(book,lines,packet,2,3,"m",answer(req,data)))
    def load(uid,sig):
        assert digest(packets[uid])==sig
        return packets[uid]
    return [book,plan,atlas,queue,ledger,0,records,load,MentionIndex({"entries":[]}),guard]


def test_chapter_includes_every_line_with_or_without_a_machine_note():
    args=setup_chapter()
    b=args[0]
    t=ct.assemble(*args)
    assert t.group["runs"]==[0,1] and [r["run"] for r in t.rows]==[0,0,0,1,1,1]
    assert t.counts["lines"]==6 and t.counts["second"]==1 and t.counts["missing"]==5
    assert t.counts["drafts"]==2 and t.counts["sections_second"]==0
    assert t.rows[1]["literal_question"] and t.rows[1]["label"]=="论点"
    assert t.counts["initial_questions"]==0
    assert b.verify(t.proofs[t.rows[1]["original"]])==["研究家庭","劳作如何分工？"]
    assert t.around(2)==t.rows[1:3] and t.around(3)==t.rows[3:5]
    assert t.counts["from_questions"] and t.counts["to_alert"]
    assert t.rows[4]["label"]=="论点" and t.rows[4]["frames"][0][0]=="condition"
    marker=t.rows[4]["frames"][0][1]
    assert b.verify(t.proofs[marker])==["只有"] and t.counts["extra_alerts"]==1
    assert all(e["id"] in t.graph.affected([marker]) for e in t.links())
    assert {n["proposal"] for n in t.links()}=={None,*[e["unit"]["id"] for e in args[6][0]["entries"]]}
    for n in t.links():
        assert "".join(b.verify(t.proofs[n["word"]]))=="家庭劳作"
        assert "".join(b.verify(t.proofs[n["other"]]))=="家庭劳作"
        assert not n["retrieval_eligible"] and not n["publication_eligible"]
        assert n["kind"]=="chapter_revisit" and n["meaning"]=="unverified"
        assert n["target_index"]==4 and n in t.graph.backlinks(t.rows[4]["id"])
    assert t.seal==ct.assemble(*args).seal
    args[6]=[]
    first=ct.assemble(*args)
    assert not first.counts["drafts"] and first.counts["second"]==0
    assert all(n["proposal"] is None for n in first.links())
    assert first.rows[1]["id"]==t.rows[1]["id"] and first.seal!=t.seal


def test_withdrawal_leaves_the_other_reading_and_original_question_intact():
    args=setup_chapter()
    original=ct.assemble(*args)
    note=args[6][0]["entries"][0]["unit"]["id"]
    remaining=ct.assemble(*args,withdrawn=[note])
    assert remaining.counts["drafts"]==1 and len(remaining.links())==len(original.links())-1
    assert {n["id"] for n in remaining.links()}=={n["id"] for n in original.links() if n["proposal"]!=note}
    assert note not in remaining.graph.nodes
    for v in (original.rows[3]["heading"], original.rows[2]["original"],args[0].pages[1].key,
              original.group["id"],args[0].source["rev"],original.rows[1]["response"]):
        assert ct.assemble(*args,withdrawn=[v]) is None
    cut=ct.assemble(*args,withdrawn=[args[6][0]["id"]])
    assert cut.counts["second"]==0 and not cut.counts["drafts"]
    assert ct.assemble(*args).seal==original.seal


def test_scope_is_rederived_and_not_guessed_from_heading_order():
    args=setup_chapter()
    for n in (-1,1,3,True):
        with pytest.raises(ValueError):
            ct.assemble(*args[:5],n,*args[6:])
    for kind in ("gap","missing","unread","changed"):
        a=deepcopy(args)
        atlas,queue,ledger=a[2:5]
        if kind=="gap":
            atlas["runs"][1]["gaps"]=[2]
        if kind=="missing":
            del atlas["runs"][1]["title"]
        if kind=="unread":
            ledger["runs"][1]["counts"]["complete_runs"]=0
            ledger["replies"].pop(queue["runs"][1]["packets"][0]["input"])
        if kind=="changed":
            ledger["runs"][1]["counts"]["complete_runs"]=0
        queue.update(atlas=digest(atlas),units=digest(ct.rq.sequence.groups(atlas)))
        ledger["queue"]=digest(queue)
        with pytest.raises(ValueError):
            ct.assemble(*a)
    args[6].append(args[6][0])
    with pytest.raises(ValueError):
        ct.assemble(*args)


def test_other_sections_cannot_supply_missing_first_pass_or_cross_a_revision():
    args=setup_chapter()
    args[7]=lambda k,s:dict(input=k,model="other",reply={})
    with pytest.raises(ValueError):
        ct.assemble(*args)
    args=setup_chapter()
    args[0].source["rev"]="replacement"
    with pytest.raises(ValueError):
        ct.assemble(*args)

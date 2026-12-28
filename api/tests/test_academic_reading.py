import copy
import pytest
from catalog.services.academic_reading import Volume, Page, digest


def volume(*texts, headings=(), rev="rev"):
    src = dict(work="w",edition="e",asset="a",rev=rev,revision="ed-v",pages=len(texts))
    return Volume(src,[Page(i,str(i),str(i+7),v,digest(v)) for i,v in enumerate(texts,1)],headings)


def guard():
    pass


def test_ordered_pages_no_loss_and_exact_boundary():
    heading = dict(id="ch",order=1,page=2,start=13)
    v = volume("🌿甲乙。"*50, "字"*13+"本章。"*40, "\n ", "新页", headings=[heading])
    for width in [32,45,140,700]:
        plan = v.plan(guard,width)
        assert plan["blank"] == [3]
        seen = {}
        for part in plan["parts"]:
            assert sum(b-a for _,a,b in part["ranges"])<=width
            for n,a,b in part["ranges"]:
                assert a==seen.get(n,0)
                assert part["group"] == ("ch" if n>2 or (n==2 and a>=13) else None)
                seen[n]=b
        assert seen=={1:200,2:133,4:2}
    ref, = v.literal("乙。字字",guard)
    assert v.verify(ref)==["乙。","字字"]
    assert ref["segments"][1]["printed_label"]=="9"
    assert v.evidence([(1,198,200),(2,0,2)])==ref
    with pytest.raises(ValueError):
        volume(*(p.text for p in v.pages),rev="new").verify(ref)


def test_literal_reversible_normalization_overlap_and_barriers():
    v = volume("🌾甲 乙\n","\t丙","", "丁丁丁")
    assert not list(v.literal("甲乙丙",guard))
    ref, = v.literal("甲乙丙",guard,spacing="ignore_space")
    assert v.verify(ref)==["甲 乙\n","\t丙"]
    assert len(list(v.literal("丁丁",guard)))==2
    assert not list(v.literal("丙丁",guard,spacing="ignore_space"))
    for key,value in (("start",0),("page_id","x"),("page_number",2),("end",True)):
        changed=copy.deepcopy(ref)
        changed["segments"][0][key]=value
        with pytest.raises(ValueError):
            v.verify(changed)
    with pytest.raises(ValueError):
        list(v.literal(" ",guard))
    with pytest.raises(ValueError):
        v.evidence([(1,1,4),(1,3,4)])


def test_reject_missing_page_wrong_bytes_and_stop():
    with pytest.raises(ValueError):
        Volume({"pages":2},[Page(1,"a","","x",digest("x"))],[])
    with pytest.raises(ValueError):
        Volume({"pages":1},[Page(1,"a","","x",digest("y"))],[])
    def cancel():
        raise InterruptedError()
    with pytest.raises(InterruptedError):
        volume("正文").plan(cancel)


def test_repeated_running_heads_are_not_independent_chapters_or_confirmed():
    from catalog.services.academic_reading import provisional_openings
    pages=volume("第十章标题 123\n", *["第一章标题甲 | 1\n正文"]*3,
                 *["第二章标题乙\n正文"]*4).pages
    hints=provisional_openings(pages)
    assert [(h["page"],h["kind"]) for h in hints]==[(2,"provisional"),(5,"provisional")]
    assert hints[1]["corroboration"]==[5,6,7,8]
    assert not provisional_openings(pages[:4])


def test_packet_not_a_speaker_or_history_verification():
    from catalog.services.academic_units import packet,bind
    v=volume("甲认为发展只能有一种道路。","但是调查仅限某地。")
    plan=v.plan(guard)
    data,proofs=packet(v,plan,0)
    assert len(data["focus"])==2
    unit=dict(kind="理论命题",voice="作者",speaker="",stance="转述",question="如何发展",
              statement="甲认为道路单一",facets=[],term="发展",scope="某地",
              evidence=[dict(i=1,role="supports"),dict(i=2,role="qualifies")])
    answer=dict(status="有成果",units=[unit],review="")
    def parse():
        return bind(v,plan["parts"][0],answer,proofs,"model","key")
    row=parse()["units"][0]
    assert row["state"]=="machine_candidate"
    assert row["review_flags"]==["check_page_continuity","possible_report"]
    assert v.verify(row["evidence"][1]["ref"])==["但是调查仅限某地。"]
    unit["speaker"]="乙"
    with pytest.raises(ValueError,match="speaker"):
        parse()
    unit["speaker"]=""
    unit["evidence"][0]["i"]=3
    with pytest.raises(ValueError,match="evidence"):
        parse()
    answer.update(status="无成果",units=[])
    assert parse()["units"]==[]


def test_unlinked_mentions_do_not_merge_senses_or_imply_approval():
    from catalog.services.academic_links import MentionIndex
    index=MentionIndex(dict(entries=[dict(key=str(i),term=t) for i,t in
                                    enumerate(["共同体","共同","共同体","war"])]))
    v=volume("共 同体。forward war.")
    postings=index.scan(v,guard)
    found=list(index.resolved(v,postings,guard))
    assert len(found)==4
    assert len({proof["id"] for _,proof in found})==3
    with pytest.raises(ValueError,match="expired"):
        list(index.resolved(volume("共 同体。forward war.",rev="other"),postings,guard))


def test_private_backlinks_withdrawal_and_cyclic_dependencies():
    from catalog.services.academic_links import ResearchLinks,relation
    def block(k,ref,*deps,**attrs):
        return dict(id=k,refs=[ref],parents=list(deps),state="machine_candidate",kind="claim",**attrs)
    rows=[block("a","1"), block("b","2"), block("note","1",owner="self"),
          block("nested","1","note"),block("x","1","y"),block("y","1","x")]
    rel=relation("a","qualifies","b",["1","2"],"限制适用范围",provenance={"origin":"model"})
    rows.extend([rel,block("wiki","2",rel["id"]),block("expansion","2","wiki")])
    network=ResearchLinks(rows,["1","2"])
    assert network.collection(predicate="qualifies")==[rel]
    assert network.affected(["1"])=={"a",rel["id"],"wiki","expansion"}
    assert [r["id"] for r in network.backlinks("1")]==["a",rel["id"]]
    assert set(ResearchLinks(rows,["1","2"],withdrawn=["1"]).nodes)=={"b"}
    assert "note" in ResearchLinks(rows,["1","2"],owner="self").nodes
    assert "nested" not in ResearchLinks(rows,["1","2"],owner="other").nodes
    with pytest.raises(ValueError,match="reception"):
        relation("a","inherits","b",["1","2"],"术语相同",provenance={"origin":"model"})


def test_batch_checkpoint_does_not_reinfer_or_mark_missing_pages(tmp_path):
    from deep_jobs import read_batch
    from theory_jobs import Archive
    class Model:
        digest="local"
        n=0
        def generate(self,*args):
            self.n+=1
            return dict(status="仅语境",units=[],review="")
    m=Model()
    v=volume("短句。"*40)
    plan=v.plan(guard,width=32)
    with Archive(tmp_path/"trials") as a:
        row=read_batch(v,plan,m,a,guard,limit=1)
        assert m.n==1 and row["pending"]>0
        row=read_batch(v,plan,m,a,guard,limit=1)
        assert row["reused"]==1 and m.n==2
        (a.root/"PAUSE").touch()
        with pytest.raises(InterruptedError):
            read_batch(v,plan,m,a,guard,limit=1)
        assert m.n==2


def test_chapter_and_leaf_holds_cannot_count_gaps_as_read():
    from catalog.services.academic_reading import leaf_states
    from catalog.services.academic_wiki import chapter_view
    v=volume("甲提出一个问题。"*15)
    plan=v.plan(guard,width=32)
    trace=dict(snapshot=v.snapshot,plan=digest(plan),by_order=[[3,[0,1]],[4,[0]]])
    row=dict(status="仅语境",proof=plan["parts"][0]["proof"],group=None,approval="unreviewed",units=[])
    assert dict(leaf_states(trace,plan,{0:row}))=={3:"尚未处理",4:"已读仅语境"}
    assert chapter_view(v,plan,{0:row},[])["status"]["pending"]==len(plan["parts"])-1
    with pytest.raises(ValueError):
        chapter_view(v,plan,{0:dict(row,approval="published")},[])


def test_cross_book_mentions_restrict_both_sides():
    from catalog.services.academic_wiki import cross_work_links
    pages=[dict(edition="a",revision="r",entries=[dict(kind="work",target="other",
             locations=[dict(id="excerpt")])])]
    allowed=dict(a=dict(work="original",revision="r"),b=dict(work="other",revision="s"))
    assert len(cross_work_links(pages,allowed))==1
    assert not cross_work_links(pages,{"a":allowed["a"]})
    assert not cross_work_links(pages,{"b":allowed["b"]})
    assert not cross_work_links(pages,dict(allowed,a=dict(work="original",revision="new")))


def test_protected_rerank_preserves_prefix_and_merges_annotations():
    from catalog.services.retrieval.academic_rank import protected_candidates
    base=[{"id":str(i)} for i in range(60)]
    add=[dict(id="30",paths=[{"id":"source"}]),dict(id="38"),dict(id="109")]
    r=protected_candidates(base,add)
    assert [x["id"] for x in r["pool"]]==[str(i) for i in range(32)]
    assert r["pool"][30]["paths"]==[dict(id="source")]
    assert [x["id"] for x in r["context"]]==["38","109"]
    assert protected_candidates(base[:2],add,limit=3)["admitted"]==1
    literal=protected_candidates(base,add,literal=True)
    assert literal["pool"]==base[:32] and not literal["context"]


def test_operations_dashboard_is_aggregate_and_enforces_holds(tmp_path,monkeypatch):
    import sys
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import compilation_status as panel
    root=tmp_path/"analysis"
    root.mkdir(mode=0o700)
    panel.record(root,"read","finished_batch",dict(processed=4,text="原文",holds=2))
    assert panel.status(root)["reports"]["read"]["counts"]=={"processed":4,"holds":2}
    for action in ["hold","cancel","release"]:
        panel.control(root,action)
        assert panel.status(root)["request"]==action
    (root/"PAUSE").touch()
    panel.control(root,"release")
    assert panel.request(root)=="manual"
    with pytest.raises(ValueError):
        panel.control(root,"start")
    (root/"links.status.jsonl").symlink_to(root/"requests.jsonl")
    with pytest.raises(ValueError):
        panel.status(root)


def test_argument_review_does_not_create_influence_or_survive_withdrawal():
    from catalog.services.academic_synthesis import prepare_pair,bind_pair,proposals,argument_dossier
    from catalog.services.academic_wiki import chapter_view
    v=volume("一个命题。限定条件。")
    plan=v.plan(guard)
    def candidate(name,kind,x,y):
        return dict(id=name,kind=kind,voice="作者",statement="命题需要适用条件",scope="",stance="肯定",
                    term="命题",question="命题何以成立",state="machine_candidate",review_flags=[],edition="e",
                    evidence=[dict(role="supports",ref=v.evidence([(1,x,y)]))])
    a,b=candidate("a","理论命题",0,5),candidate("b","理论限定",5,10)
    assert list(proposals([a,b]))==[("a","b")]
    data,_=prepare_pair(a,b,{"e":v})
    assert data["right"]["evidence"][0][-1]==["限定条件。"]
    verdict=dict(predicate="qualifies",direction=1,left=1,right=1,reason="补充限制")
    link=bind_pair(a,b,verdict,"model","key")["relation"]
    assert link["subject"]=="b" and link["target"]=="a"
    with pytest.raises(ValueError):
        bind_pair(a,b,dict(verdict,predicate="inherits"),"model","key")
    reading={0:dict(group=None,proof=plan["parts"][0]["proof"],units=[a,b],approval="unreviewed",status="有成果")}
    result=argument_dossier(chapter_view(v,plan,reading,[link]))
    assert len(result["relations"])==1 and result["questions"]=={"命题何以成立":["a","b"]}
    hidden=argument_dossier(chapter_view(v,plan,reading,[link],withdrawn=[b["evidence"][0]["ref"]["id"]]))
    assert hidden["relations"]==[] and hidden["questions"]=={"命题何以成立":["a"]}


def test_no_private_or_expired_supplement():
    from catalog.services.retrieval.academic_rank import current_support
    v=volume("研究理论问题。")
    ref=v.evidence([(1,0,7)])
    node=dict(id="u",state="machine_candidate",voice="作者",term="理论",question="研究理论问题",
              statement="研究理论问题",evidence=[dict(role="supports",ref=ref)])
    rows={"a":dict(edition="e",revision="rev",segments=[dict(page_number=1,start=0,end=7)])}
    def marks(rec,**params):
        return current_support("研究理论",rows,[rec],terms=[],allowed={("e","rev","ed-v")},**params)
    assert marks(node)=={"a":[("u","supports")]}
    assert not marks(dict(node,owner="reader"))
    assert not marks(node,literal=True)
    rows["a"]["revision"]="new"
    assert not marks(node)


def test_exhaustive_sweep_matches_independent_literal_at_page_edges():
    from catalog.services.academic_reading import literal_inventory
    v=volume("甲甲甲甲甲", "乙","乙乙","", "甲乙甲","乙甲甲")
    qs={"a":"甲甲甲","b":"甲乙乙","c":"乙乙甲","d":"甲乙甲"}
    hits=literal_inventory(v,qs,guard)
    for k,q in qs.items():
        assert hits[k]==list(v.literal(q,guard))
    with pytest.raises(ValueError):
        literal_inventory(v,dict(a="甲",b="甲乙"),guard)


def test_literal_cursor_does_not_lose_overlaps_or_leak_old_scope(monkeypatch):
    from catalog.services.retrieval import academic_exact as exact
    books=[volume("甲甲", "甲甲甲"),volume("甲甲",rev="rev2")]
    ids=[dict(edition=str(i)) for i in range(2)]
    monkeypatch.setattr(exact,"live_scope",lambda user,eds:(user,[],ids))
    monkeypatch.setattr(exact,"authorized_volume",lambda item,*_,**kw:books[int(item["edition"])])
    data=dict(user="user1",queries={"1":"甲甲"},guard=guard,max_hits=2,batch_size=2)
    first=exact.literal_batch(**data)
    assert not first["complete"] and first["processed"]==0
    for params in (dict(user="user2"),dict(queries={"1":"甲"}),dict(spacing="ignore_space")):
        with pytest.raises(ValueError,match="obsolete_cursor"):
            exact.literal_batch(**{**data,**params},cursor=first["cursor"])
    with pytest.raises(ValueError,match="resume_position_missing"):
        exact.literal_batch(**data,cursor=dict(first["cursor"],last="x"*64))
    results=first["hits"][:]
    step=first
    while step["cursor"]:
        step=exact.literal_batch(**data,cursor=step["cursor"])
        results+=step["hits"]
    assert step["complete"] and step["processed"]==2
    assert [r["proof"] for r in results]==[ref for book in books for ref in book.literal("甲甲",guard)]
    snapshots=iter([("user1",[],ids),("user1",[],ids[:1])])
    monkeypatch.setattr(exact,"live_scope",lambda *a:next(snapshots))
    with pytest.raises(ValueError,match="access_changed"):
        exact.literal_batch(**data)


def test_console_success_needs_api_and_controls():
    from d2_console import observed
    models=dict(ok=True,value=dict(cards=2,tabs=[2,1]))
    assert observed("models",models,dict(seen=dict(models=1)))
    assert not observed("models",models,dict(seen={}))
    assert not observed("models",dict(ok=True,value=dict(cards=1,tabs=[1,0])),dict(seen=dict(models=1)))
    assert not observed("queue",dict(ok=True,value=dict(visible=True,error=1)),dict(seen=dict(queue=1)))
    assert not observed("history",dict(ok=True,value=dict(items=1,selected=0)),dict(seen=dict(history=1)))


def test_derived_note_and_lead_revoke_through_argument(monkeypatch):
    from catalog.services import academic_notebook as notes
    from catalog.services.academic_links import relation
    v=volume("甲命题。有限制。另一个立场。")
    def node(k,a,b):
        return dict(id=k,state="machine_candidate",kind="理论命题",voice="作者",edition="e",
                    stance="肯定",statement="![[非授权]]",scope="地区",review_flags=[],
                    evidence=[dict(role="supports",ref=v.evidence([(1,a,b)]))])
    a,b,c=node("a",0,4),node("b",4,8),node("c",8,14)
    ka,kb,kc=(row["evidence"][0]["ref"]["id"] for row in [a,b,c])
    edge=relation("b","qualifies","a",[ka,kb],"限定了适用地区",provenance={"model":"local"})
    def view(*withdrawn):
        return notes.Notebook([a,b,c,edge,dict(c,id="private",owner="reader")],{"e":v},withdrawn=withdrawn)
    before=view()
    assert "private" not in before.notes
    assert len(before.graph.collection(kind="reading_lead"))==4
    impact=before.graph.affected([kb])
    after=view(kb)
    assert before.graph.nodes.keys()-after.graph.nodes.keys()==impact
    assert after.notes=={k:before.notes[k] for k in ("a","c")}
    assert view().dependency_map()==before.dependency_map()
    assert "b" in dict(before.local(kb)) and kc not in dict(before.local(ka))
    assert len(before.local("a",limit=2))==2
    with pytest.raises(ValueError):
        notes.Notebook([a,b,c,dict(edge,refs=[ka,kc])],{"e":v})
    monkeypatch.setattr(notes,"page_link",lambda ref:"/reader")
    with pytest.raises(ValueError):
        before.markdown([edge["id"]])
    out=before.markdown(["a","b",edge["id"]])
    assert "![[非授权]]" not in out and before.notes["c"] not in out
    assert out.count(" ^")==3 and before.notes["a"] in out
    with pytest.raises(ValueError):
        after.markdown(["b"])


def test_outline_coverage_and_rollback(tmp_path):
    from catalog.services.academic_outline import outline
    from catalog.services.academic_links import ResearchLinks
    from catalog.services.knowledge_compilation_plan import SynthesisCoverageError
    from theory_jobs import Archive
    class Local:
        digest="fixture"
        def generate(self,prompt,data,schema,limit):
            return dict(summary="问题",development="一个例子",limitations="范围待核",
                        covered_units=data["source_units"])
    nodes={str(i):dict(id=str(i),parents=[],refs=["ref"+str(i)],kind="理论命题",
                       state="machine_candidate",statement="示例") for i in range(4)}
    view=dict(nodes=nodes,status={},backlinks={},chapters=[dict(units=list(nodes),windows=4,processed=4)])
    with Archive(tmp_path) as store:
        def run(limit,source=view,model=Local()):
            return outline(source,model,store,guard,limit=limit)
        first=run(1)
        assert first["invoked"]==1 and not first["volume"]
        full=run(5)
        assert full["invoked"]==3 and full["volume"]
        assert run(5)["invoked"]==0
        assert not run(5,dict(view,status={"待补读":1}))["volume"]
        assert not run(5,dict(view,chapters=[dict(view["chapters"][0],processed=3)]))["records"]
        graph=ResearchLinks([*nodes.values(),*full["records"]],["ref"+k for k in nodes],withdrawn=["ref0"])
        assert full["volume"] not in graph.nodes and "1" in graph.nodes
        class Broken(Local):
            digest="fixture2"
            def generate(self,*args):
                return dict(super().generate(*args),covered_units=["1"])
        with pytest.raises(SynthesisCoverageError):
            run(1,model=Broken())


def test_matched_treatment_lifts_within_edition_only():
    from d2_compare import treatment
    v=volume("研究理论定义。")
    proof=v.evidence([(1,0,7)])
    node=dict(id="u",state="machine_candidate",kind="概念界定",voice="作者",term="理论",question="研究理论定义",
              statement="研究理论的定义",evidence=[dict(role="supports",ref=proof)],edition="e")
    def passage(ed,n):
        return dict(edition=ed,revision="rev",segments=[dict(page_number=n,start=0,end=7)])
    data=dict(arms={"C":["first","other","low"]},ids={"W_pool":["first","other","low","more"]},
        refs=dict(first=passage("e",2),other=passage("other",1),low=passage("e",4),more=passage("e",1)),
        times={})
    allowed=[v.source]
    assert treatment(data,"研究理论定义",[node],allowed)["arms"]["D2"]==["first","other","more"]
    assert data["arms"]["C"]==["first","other","low"]
    assert data["annotations"]["entered"]==["more"]
    assert treatment(data,"“研究理论定义”",[node],allowed)["arms"]["D2"]==data["arms"]["C"]
    expired=dict(proof,rev="old")
    changed=dict(node,evidence=node["evidence"]+[dict(role="qualifies",ref=expired)])
    assert treatment(data,"研究理论定义",[changed],allowed)["arms"]["D2"]==data["arms"]["C"]


def test_cross_comparison_requires_two_active_sources_and_resumes(tmp_path):
    from d2_work import cross
    from theory_jobs import Archive
    from catalog.services.academic_reading import Volume
    v=volume("甲引出一个概念。")
    other=volume("乙也讨论概念。",rev="rev2")
    w=Volume(dict(other.source,edition="w"),other.pages,[])
    def current(book):
        ed=book.source["edition"]
        return dict(id=ed,state="machine_candidate",voice="作者",kind="概念界定",scope="",term="概念",
             question="何为概念",statement="界定概念",edition=ed,
             evidence=[dict(role="supports",ref=book.evidence([(1,0,7)]))])
    class TestModel:
        digest="fixture"
        def generate(self,system,data,schema,limit):
            assert data["sameEdition"] is False and "inherits" not in schema["properties"]["predicate"]["enum"]
            return dict(predicate="compares",direction=0,left=1,right=1,reason="对读定义")
    books={"e":v,"w":w}
    units={k:current(b) for k,b in books.items()}
    with Archive(tmp_path) as store:
        result=cross(books,units,TestModel(),store,guard,1)
        assert result["relations"]==1
        assert cross(books,units,TestModel(),store,guard,0)==result
        with pytest.raises(ValueError):
            cross({"e":v},units,TestModel(),store,guard,1)


def test_speaker_and_attribution_anchored_separately():
    from catalog.services.academic_units import packet,bind
    v=volume("乙转述甲的发现。只在当地有效。")
    plan=v.plan(guard)
    _,proofs=packet(v,plan,0)
    facets=[dict(field="提出者",quote="甲",i=1),dict(field="转述者",quote="乙",i=1),
            dict(field="地域",quote="当地",i=2)]
    unit=dict(kind="经验发现",voice="被引学者",stance="转述",speaker="乙",term="",statement="转述限定",
              question="适用范围",scope="当地",facets=facets,
              evidence=[dict(i=1,role="supports"),dict(i=2,role="qualifies")])
    def bound():
        return bind(v,plan["parts"][0],dict(status="有成果",review="",units=[unit]),proofs,"local","key")
    fields=bound()["units"][0]["facets"]
    assert [v.verify(f["ref"])[0] for f in fields]==["甲","乙","当地"]
    facets[2]["i"]=1
    with pytest.raises(ValueError,match="facet_text_changed"):
        bound()
    facets[2]["i"]=2
    unit["evidence"].pop()
    with pytest.raises(ValueError,match="unbound_facet"):
        bound()


def test_masked_pool_no_machine_votes_and_no_false_zeroes():
    from d2_assess import ARMS,masked,score
    ref=dict(anchor="a",edition="e",revision="v",segments=[dict(page_number=1,start=0,end=2)])
    rec=dict(key="q",arms={k:["x","y"] for k in ARMS},refs={"x":ref,"y":dict(ref,anchor="b")})
    form=masked(rec,"stamp")
    assert set(form)=={"question","assessment","answerable","candidates"}
    assert len(form["candidates"])==2 and "arms" not in form
    with pytest.raises(ValueError):
        score(rec,"stamp",form)
    form.update(source="human",adjudicated=True,answerable=True)
    for row in form["candidates"]:
        row.update(source="human",adjudicated=True,page_checked=True,quote_checked=True,conditions_checked=True,
                   attribution_checked=True,relevance_grade=0,review_seconds=30,role="unrelated")
    assert score(rec,"stamp",form)["arms"]["A"]["status"]=="no_positive_in_pool"
    form["answerable"]=False
    assert score(rec,"stamp",form)["arms"]["A"]["false_claim"] is None
    form["answerable"]=True
    form["candidates"][0].update(relevance_grade=3,role="direct")
    grades=score(rec,"stamp",form)
    assert grades["seconds"]==60 and grades["arms"]["D2"]["recall_at_20"]==1
    assert grades["arms"]["D2"]["top3_direct"]
    form["candidates"][0]["source"]="machine"
    with pytest.raises(ValueError):
        score(rec,"stamp",form)


def test_monitor_writer_and_operation_lock_are_distinct(tmp_path,monkeypatch):
    from pathlib import Path
    from theory_jobs import Archive
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import compilation_status as panel, weknora_control as wk
    root=tmp_path/"trial"
    root.mkdir(mode=0o700)
    (root/"agents").mkdir(mode=0o700)
    monkeypatch.setattr(wk,"ROOT",root)
    monkeypatch.setattr(wk,"snapshot",lambda:dict(ready=False))
    with Archive(root/"artifacts"):
        assert panel.status(root)["busy"]
    assert not panel.status(root)["busy"]
    with wk.exclusive_operation():
        assert wk.control("status")==dict(ready=False)
        for action in ("start","stop"):
            with pytest.raises(RuntimeError):
                wk.control(action)


def test_resource_cycle_never_infers_migration_net():
    from d2_resources import SERVICES,METRICS,summarize
    def batch(phase,level):
        return [dict(at=i+{"A_before":0,"B":10,"A_after":20}[phase],phase=phase,metrics=dict.fromkeys(METRICS,level)|dict(pressure="normal"),
                     services=[dict(name=k,state="ready" if phase=="B" else "stopped",rss=None)
                               for k in SERVICES]) for i in range(6)]
    before=batch("A_before",10)
    assert summarize(before)["coexistence"] is None
    data=before+batch("B",14)+batch("A_after",11)
    summary=summarize(data)
    assert summary["migration_net"] is None
    assert summary["coexistence"]["memory"]==dict(vs_before=4,vs_after=3,baseline_drift=1)
    assert summary["windows"]["B"]["tracked_main_process_rss"] is None
    data[7]["services"][0]["state"]="failed"
    with pytest.raises(ValueError):
        summarize(data)


def test_foreground_queue_stops_at_first_pause_and_cannot_spin():
    from d2_work import drain
    seen=[]
    def step(_,selection,limit,check):
        seen.append(selection[0])
        if seen==[2]:
            return dict(receipt="part1",phase="read",calls=2,pending=1,tokens=20)
        if selection==[35]:
            raise InterruptedError("pressure")
        return dict(books=1)
    saved=[]
    with pytest.raises(InterruptedError):
        drain([2,35,46],2,guard,step,saved.append,lambda _:None)
    assert seen==[2,2,35] and len(saved)==2
    with pytest.raises(RuntimeError,match="repeated_input"):
        drain([2],2,guard,lambda *_:dict(receipt="stale",calls=1),saved.append,lambda _:None)
    with pytest.raises(RuntimeError,match="no_progress"):
        drain([2],2,guard,lambda *_:dict(pending=1),saved.append,lambda _:None)
    assert drain([2,46],1,guard,step,saved.append,lambda _:None)["books"]==2


def test_research_can_reopen_current_exact_reference_without_copying_quote(db,reader_user):
    from tests.test_discovery_sessions_v308 import fixture_source
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.retrieval.academic_exact import live_scope
    from reading.academic_reference import research_reference
    from reading import research
    from rest_framework.exceptions import PermissionDenied
    ed,asset,spans,docs=fixture_source(2)
    for span in spans:
        RevisionPage.objects.create(document_revision=docs[0].document_revision,page_number=span.page_number,
            text=span.original_text,content_hash=digest(span.original_text),text_source="native")
    _,access,items=live_scope(reader_user,[str(ed.pk)])
    v=authorized_volume(items[0],access,guard,raw_only=True)
    proof=v.evidence([(1,0,8),(2,1,6)])
    from catalog.services.retrieval.academic_exact import literal_batch
    batch=literal_batch(reader_user,{"q":"真实夹具"},guard,editions=[ed.pk],for_research=True)
    assert len(batch["hits"])==2 and all(hit["research"]["proof"]==hit["proof"]["id"] for hit in batch["hits"])
    result=research_reference(reader_user,v,proof)
    assert result["source_status"]=="available" and "quote" not in result["reference"]
    assert research.resolve_reference(result["reference"],reader_user,strict=True)["quote"]=="\n".join(v.verify(proof))
    with pytest.raises(PermissionDenied):
        research_reference(None,v,proof)
    asset.access_status="private"
    asset.save(update_fields=["access_status"])
    with pytest.raises(ValueError):
        research_reference(reader_user,v,proof)

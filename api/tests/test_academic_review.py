"""Exercise the real draft, manual decision and invalidation services in the isolated test DB."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest
from rest_framework.exceptions import ValidationError,PermissionDenied
from catalog import models as m
from catalog.services import academic_review as review, intelligence_changes as change
from catalog.services.academic_reading import authorized_volume,digest
from catalog.services.knowledge_core import page_content
from catalog.services.retrieval.academic_exact import live_scope
from tests.test_discovery_sessions_v308 import fixture_source


@pytest.fixture(autouse=True)
def local_test_modules(monkeypatch):
    base=Path(__file__).resolve().parents[2]
    for subdir in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(base/subdir))


@pytest.fixture
def material(db,admin_user):
    ed,asset,spans,docs=fixture_source(2)
    for s in spans:
        m.RevisionPage.objects.create(document_revision=docs[0].document_revision,page_number=s.page_number,
            text=s.original_text,content_hash=digest(s.original_text),text_source="native")
    _,statuses,items=live_scope(admin_user,[str(ed.pk)])
    book=authorized_volume(items[0],statuses,lambda:None,raw_only=True)
    raw=dict(status="有成果",review="",units=[dict(kind="概念界定",voice="被引学者",speaker="",stance="转述",
        question="如何确定材料范围",statement="这段材料涉及特定概念",term="夹具",scope="同一正式修订",
        evidence=[dict(i=1,role="supports"),dict(i=2,role="qualifies")],
        facets=[dict(i=2,field="成立条件",quote="正式修订")])])
    plan=book.plan(lambda:None)
    return book,plan,0,raw,"test-digest"


def submit(material,user):
    revision,rows=review.from_window(*material,user)
    cs,=review.submit_window(*material,user,list(rows))
    return cs


def decide(cs,user):
    decisions=[dict(id=str(i.pk),decision="accepted") for i in cs.items.all()]
    return change.review(cs.pk,decisions,user,expected_version=cs.version)


def accept(cs,user):
    cs=decide(cs,user)
    return change.apply(cs.pk,[str(i.pk) for i in cs.items.all()],user,request_id=uuid4(),expected_version=cs.version)


def test_submission_is_idempotent_and_machine_never_confirms_itself(material,admin_user,reader_user):
    with pytest.raises(PermissionDenied):
        submit(material,reader_user)
    cs=submit(material,admin_user)
    assert cs.origin=="academic_compilation" and cs==submit(material,admin_user)
    assert cs.items.filter(decision="pending").count()==2 and not m.Assertion.objects.exists()
    ids=list(cs.items.values_list("pk",flat=True))
    receipt=change.apply(cs.pk,ids,admin_user,request_id=uuid4(),expected_version=cs.version)
    assert not receipt["saved"] and len(receipt["blocked"])==2 and not m.KnowledgePage.objects.exists()
    cs.refresh_from_db()
    receipt=accept(cs,admin_user)
    assert receipt["publication"]=="drafts_only" and len(receipt["saved"])==2,receipt
    statement=m.Assertion.objects.get()
    assert statement.status=="draft" and statement.expression=="paraphrase"
    assert statement.origin["academic_source"]["voice"]=="被引学者"
    assert statement.origin["social_review_status"]=="pending"
    assert statement.origin["social_context"]["qualifiers"][0]["evidence"]==["e1"]
    assert set(statement.evidence.values_list("stance",flat=True))=={"supports","qualifies"}
    assert statement.sources.get().attribution_id is None
    page=m.KnowledgePage.objects.get()
    block,=page_content(page)[0]
    assert not page.body_blocks and block["origin"]=="academic_compilation" and not block["human_edited"]
    assert set(page.dependencies.values_list("source_type",flat=True))>={"anchor","document_revision","assertion","work"}


def test_withdrawn_edition_cannot_be_applied_after_approval(material,admin_user):
    cs=decide(submit(material,admin_user),admin_user)
    asset=cs.document_revision.asset
    asset.access_status="private"
    asset.save(update_fields=["access_status"])
    with pytest.raises(ValidationError):
        change.apply(cs.pk,list(cs.items.values_list("pk",flat=True)),admin_user,request_id=uuid4(),expected_version=cs.version)
    assert not m.Assertion.objects.exists()


def test_review_prevents_silent_loss_of_original_provenance(material,admin_user):
    cs=submit(material,admin_user)
    claim=cs.items.get(kind="assertion")
    modified=deepcopy(claim.payload)
    modified["academic_source"]["voice"]="作者"
    with pytest.raises(ValidationError):
        change.review(cs.pk,[dict(id=str(claim.pk),payload=modified,decision="accepted")],
                      admin_user,expected_version=cs.version)
    material[3].update(status="待补读",review="需要重新核对声音")
    assert review.from_window(*material,admin_user)[1]=={}


def test_existing_wiki_block_cannot_follow_a_withdrawn_claim(material,admin_user):
    from catalog.services.knowledge_workspace import block_dependency_state
    from catalog.services.academic_relations import submit_withdrawal,publish_withdrawals
    from catalog.services.knowledge_workspace import source_hash,sync_dependencies
    assert len(accept(submit(material,admin_user),admin_user)["saved"])==2
    statement=m.Assertion.objects.get()
    page=m.KnowledgePage.objects.get()
    blocks,revision=page_content(page)
    preserved=deepcopy(blocks)
    another=m.Entity.objects.create(kind="concept",label="独立研究问题")
    other=m.KnowledgePage.objects.create(entity=another,title="比较研究",slug="test-comparison",body_blocks=blocks)
    sync_dependencies(other,blocks)
    assert block_dependency_state(other,blocks[0]["id"])["reason"]=="current"
    withdrawal=submit_withdrawal(statement,admin_user,request_id=uuid4(),
        base_hash=source_hash("assertion",statement.pk),reason="解释需复查")
    assert len(accept(withdrawal,admin_user)["saved"])==2
    original=m.KnowledgePage.objects.get(pk=withdrawal.subject_page_id)
    remaining,_=page_content(original)
    assert not remaining
    publish_withdrawals(original,remaining,admin_user)
    statement.refresh_from_db()
    assert statement.status=="withdrawn" and statement.evidence.count()==2
    dependent=other if original.pk==page.pk else page
    assert block_dependency_state(dependent,blocks[0]["id"])["reason"]!="current"
    revision.refresh_from_db()
    assert revision.materialized_preview["body_blocks"]==preserved
    sync_dependencies(dependent)
    assert dependent.dependencies.get(source_type="assertion").stale
    assert not block_dependency_state(dependent,blocks[0]["id"])["eligible"]


def test_actual_term_form_is_retained_and_words_are_not_joined():
    rows=[dict(segments=[dict(page_number=2,start=88,exact="“科\n 学”与科学并存。甲甲甲。a b。pretest test")])]
    forms=review.grounded_forms("科学",rows)
    assert [r["exact"] for r in forms]==["科\n 学","科学"]
    assert forms[0]["start"]==89 and forms[0]["end"]==93
    assert len(review.grounded_forms("甲甲",rows))==2
    assert not review.grounded_forms("ab",rows)
    assert len(review.grounded_forms("test",rows))==1


def citation(source):
    kind="assertion" if isinstance(source,m.Assertion) else "knowledge_page"
    return dict(id=str(uuid4()),type="analysis",text="学术关系待复查",
                references=[dict(type=kind,id=str(source.pk))])


def cited_page(*blocks):
    from catalog.services.knowledge_workspace import sync_dependencies
    page=m.KnowledgePage.objects.create(slug=str(uuid4()),title="学术比较",body_blocks=list(blocks))
    sync_dependencies(page)
    return page


def test_multihop_change_before_delivery_after_event_and_after_rebuild(db,monkeypatch):
    from catalog.services import knowledge_compilation as compilation
    from catalog.services.knowledge_workspace import invalidate_source,block_dependency_state,sync_dependencies
    calls=[]
    monkeypatch.setattr(compilation,"request_page_refresh",calls.append)
    first=m.Assertion.objects.create(text="解释一")
    second=m.Assertion.objects.create(text="解释二")
    direct=cited_page(citation(first))
    mid=cited_page(citation(direct))
    leaf=cited_page(citation(mid),citation(second))
    unrelated=cited_page(citation(second))
    def valid(page,i=0):
        return block_dependency_state(page,page.body_blocks[i]["id"])["eligible"]
    assert all(map(valid,[direct,mid,leaf,unrelated]))
    first.status="withdrawn"
    first.save(update_fields=["status"])
    assert not any(map(valid,[direct,mid,leaf]))
    assert valid(leaf,1) and valid(unrelated)
    assert not m.KnowledgeBlockDependency.objects.filter(stale=True).exists()
    invalidate_source("assertion",first.pk)
    invalidate_source("assertion",first.pk)
    assert calls==[sorted([p.pk for p in (direct,mid,leaf)])]
    assert m.KnowledgeBlockDependency.objects.filter(stale=True).count()==3
    assert not unrelated.dependencies.filter(stale=True).exists()
    for p in (direct,mid,leaf):
        sync_dependencies(p)
    assert not any(map(valid,[direct,mid,leaf])) and valid(leaf,1) and valid(unrelated)


def test_cycles_are_links_not_evidence_and_diamond_has_no_false_cycle(db):
    from catalog.services.knowledge_workspace import block_dependency_state,sync_dependencies,invalidate_source
    first=m.Assertion.objects.create(text="待核")
    one=cited_page(citation(first))
    left=cited_page(citation(one))
    right=cited_page(citation(one))
    refs=citation(left)
    refs["references"]+=citation(right)["references"]
    top=cited_page(refs)
    assert block_dependency_state(top,refs["id"])["eligible"]
    one.body_blocks.append(citation(top))
    one.save(update_fields=["body_blocks"])
    for page in (one,left,right,top):
        sync_dependencies(page)
    assert not block_dependency_state(top,refs["id"])["eligible"]
    assert block_dependency_state(one,one.body_blocks[0]["id"])["eligible"]
    first.text="更正"
    first.save(update_fields=["text"])
    invalidate_source("assertion",first.pk)
    assert top.dependencies.filter(stale=True).count()==2
    assert one.dependencies.filter(source_type="knowledge_page").exists()


def test_current_archive_handoff_stops_if_binding_disagrees(material,admin_user):
    from catalog.services.academic_units import VERSION,bind,packet,PROMPT,schema
    book,plan,index,raw,model=material
    shown,proofs=packet(book,plan,index)
    part=plan["parts"][index]
    key=digest([VERSION,model,book.snapshot,part,PROMPT,schema(len(proofs)),shown])
    bound=digest(["bound",key,VERSION])
    data={key:raw,bound:bind(book,part,raw,proofs,model,key)}
    from d2_review import handoff
    def view(m=model):
        return handoff(book,plan,index,m,data,admin_user,lambda:None)
    result=view()
    assert result["disposition"]=="requires_editor" and result==view()
    row,=result["requests"]
    assert row["terms"] and row["block"] and row["evidence"]
    assert not m.ChangeSet.objects.exists()
    assert view("other")["state"]=="unread"
    data[bound]["status"]="仅语境"
    with pytest.raises(ValueError,match="changed_binding"):
        view()


def test_masked_questions_do_not_reward_a_missing_second_book():
    from d2_four import ARMS,blind,book_ranks,aggregate,summary
    ref=dict(anchor="a",edition="e",revision="rev",segments=[dict(page_number=1,start=0,end=8)])
    row=dict(key="q",arms={arm:["doc"] for arm in ARMS},refs={"doc":ref})
    hypothesis=dict(category="学术对话",catalogue_hypotheses=["one","two"])
    card=blind(row,"sealed")
    assert len(card["candidates"])==1 and "arms" not in card and "work" not in card
    assert card["candidates"][0]["relevance_grade"] is None
    row["arms"]["D"].append("different")
    row["refs"]["different"]=dict(ref,anchor="b",edition="f")
    ranks=book_ranks(row,{"e":"one","f":"two"},hypothesis)
    assert ranks["D"]==dict(first=1,all=2) and ranks["A"]["all"]==21
    stats=aggregate({"multiple":[ranks]})["multiple"]
    assert stats["D_C"]["all"]=={"earlier":1} and stats["B"]["all"]["20"]==0
    assert not book_ranks(row,{},dict(category="缺证核查",catalogue_hypotheses=[]))
    assert summary(list(range(1,21)))==dict(n=20,p50=10.5,p95=19)
    row["refs"]["different"]["anchor"]="a"
    with pytest.raises(ValueError):
        blind(row,"sealed")


def test_blind_desk_only_records_rebound_first_readings(material,admin_user,reader_user,tmp_path,monkeypatch):
    import json
    import blind_review as br
    base=tmp_path/"private"
    base.mkdir(mode=0o700)
    book=material[0]
    key=str(uuid4())
    src=book.source
    ref=dict(anchor=key,id="locked",edition=src["edition"],revision=src["rev"],asset=src["asset"],
             checksum="c",segments=[[1,2,5]],source_revision=src["revision"],segment_hashes=["p"])
    monkeypatch.setattr(br,"BASE",base)
    monkeypatch.setattr(br,"load_queue",lambda:[("未公开的问题",ref)])
    loc=dict(anchor_id=key,edition_id=src["edition"],document_revision_id=src["rev"],work_id=src["work"],
        asset_id=src["asset"],content_hash="c",exact="未公开原文",segments=[dict(page_number=1,start=2,end=5,content_hash="p")])
    monkeypatch.setattr(br,"current_source_locators",lambda rows,statuses:{key:loc})
    with pytest.raises(PermissionError):
        br.open_item(reader_user,{})
    response=br.open_item(admin_user,{})
    assert not response["saved"] and response["pages"]==[1] and not list(base.iterdir())
    data=dict(id="locked",role="direct",seconds=12.5,**dict.fromkeys(br.CHECKS,True))
    for diff in ({"id":"stale"},{"attribution_checked":False},{"adjudicated":True},{"seconds":0},{"seconds":float("nan")}):
        with pytest.raises(ValueError):
            br.open_item(admin_user,dict(index=0,decision={**data,**diff}))
    loc["segments"][0]["content_hash"]="withdrawn"
    with pytest.raises(ValueError):
        br.open_item(admin_user,dict(index=0,decision=data))
    assert not list(base.iterdir())
    loc["segments"][0]["content_hash"]="p"
    for _ in range(2):
        assert br.open_item(admin_user,dict(index=0,decision=data))["saved"]
    path,=base.iterdir()
    saved=json.loads(path.read_bytes())
    assert not saved["adjudicated"] and saved["state"]=="individual"
    assert "未公开" not in str(saved) and "question" not in saved and "exact" not in saved
    monkeypatch.setattr(br,"edition_scope_records",lambda statuses:[])
    with pytest.raises(ValueError):
        br.open_item(admin_user,dict(index=0))


def test_two_step_application_rechecks_prior_statement(material,admin_user):
    cs=decide(submit(material,admin_user),admin_user)
    assertion=cs.items.get(kind="assertion")
    patch=cs.items.get(kind="wiki_patch")
    result=change.apply(cs.pk,[str(assertion.pk)],admin_user,request_id=uuid4(),expected_version=cs.version)
    assert len(result["saved"])==1 and not m.KnowledgePage.objects.exists()
    statement=m.Assertion.objects.get()
    statement.status="withdrawn"
    statement.save(update_fields=["status"])
    cs.refresh_from_db()
    with pytest.raises(ValidationError,match="失效"):
        change.apply(cs.pk,[str(patch.pk)],admin_user,request_id=uuid4(),expected_version=cs.version)
    assert not m.KnowledgePage.objects.exists()


def test_paraphrase_and_wiki_need_consistent_edit_or_explicit_decision(material,admin_user):
    cs=submit(material,admin_user)
    claim=cs.items.get(kind="assertion")
    patch=cs.items.get(kind="wiki_patch")
    amended=deepcopy(claim.payload)
    amended["text"]="审核人对原文范围的修订"
    cs=change.review(cs.pk,[dict(id=str(claim.pk),payload=amended,decision="accepted"),
        dict(id=str(patch.pk),decision="accepted")],admin_user,expected_version=cs.version)
    with pytest.raises(ValidationError,match="同步"):
        change.apply(cs.pk,[str(claim.pk),str(patch.pk)],admin_user,request_id=uuid4(),expected_version=cs.version)
    assert not m.Assertion.objects.exists()
    revised=deepcopy(patch.payload)
    revised["block"]["text"]=amended["text"]
    cs=change.review(cs.pk,[dict(id=str(patch.pk),payload=revised,decision="accepted")],
                     admin_user,expected_version=cs.version)
    result=change.apply(cs.pk,[str(claim.pk),str(patch.pk)],admin_user,request_id=uuid4(),expected_version=cs.version)
    assert len(result["saved"])==2
    assert m.Assertion.objects.get().origin["academic_source"]["generated_text_hash"]==digest(claim.payload["text"])
    block,=page_content(m.KnowledgePage.objects.get())[0]
    assert block["human_edited"] and block["text"]==amended["text"]


def test_work_trace_differentiates_missing_pool_and_ranking():
    from d2_four import trace_works
    record=dict(ids=dict(s_sparse=["a","b"],s_dense=["c"],s_contextual=[],S_pool=["a","b"],
                         patched=["b"],dense=["c"],W_pool=["b"],D_pool=["a"]),
                entered=["a"],arms=dict(A=["a"],B=[],C=["b"],D=["a"]),
                refs={k:dict(edition=k) for k in "abc"})
    got=trace_works(record,dict(zip("abcd","ABCD")),dict(catalogue_hypotheses=list("ABCD")))
    assert got["A"]==dict(top20=1,pool_only=1,before_pool_only=1,absent=1)
    assert got["C"]==dict(top20=1,before_pool_only=1,absent=2)
    assert got["D"]==dict(top20=1,before_pool_only=1,absent=2)


def test_recovery_reuses_sentence_ids_and_does_not_overwrite_the_original(material,admin_user,monkeypatch):
    import d2_recover as recovery
    from catalog.services.academic_units import packet
    book,plan,index,_,model=material
    data,proofs=packet(book,plan,index)
    monkeypatch.setattr(recovery,"WIDTH",1)
    assert len(proofs)>1
    pieces=list(recovery.divide(data))
    assert [ids[0] for ids,_ in pieces]==list(proofs)
    assert [p["focus"][0][1:] for _,p in pieces]==[r[1:] for r in data["focus"]]
    class Cached(dict):
        def step(self,phase,key,fn,guard):
            assert phase=="sentence-recovery" and key not in self
            guard()
            self[key]=fn()
            return self[key]
    archive=Cached()
    def generate(prompt,data,schema,cap):
        assert len(data["focus"])==1 and data["focus"][0][0]==1
        return dict(status="有成果",review="",more=False,units=[dict(kind="理论命题",voice="未明",speaker="",
            stance="未明",question="一个问题",statement="机器候选",scope="",term="",
            evidence=[dict(part=1,field="整句",role="supports")])])
    def batch(n):
        return recovery.recover(book,plan,index,model,archive,lambda:None,generate=generate,limit=n)
    partial,calls=batch(1)
    assert calls==1 and partial["pending"]>0 and partial["parent"] not in archive
    with pytest.raises(ValueError,match="unread_children"):
        recovery.previews(partial,book,admin_user,lambda:None)
    full,calls=batch(len(proofs))
    assert calls==len(proofs)-1 and full["pending"]==0 and batch(1)==(full,0)
    assert not full["original_experiment_eligible"] and full["parent"] not in archive
    for i,c in enumerate(full["children"],1):
        assert c["reading"]["units"][0]["evidence"][0]["ref"]==proofs[i]
    view=recovery.previews(full,book,admin_user,lambda:None)
    assert len(view["proposals"])==len(proofs) and not m.ChangeSet.objects.exists()
    assert all(r["kind"]!="reading_lead" for r in view["dependencies"].values())
    # Last group failed on a literal. A narrower retry cannot become a finished
    # reading or an editorial proposal, even when it returned one "complete" unit.
    original=full["children"][-1]["key"]
    del archive[original]
    def retry(prompt,data,shape,cap):
        assert shape["properties"]["units"]["items"]["properties"]["term"]["enum"]==[""]
        return generate(prompt,data,shape,cap)
    held,calls=recovery.recover(book,plan,index,model,archive,lambda:None,
                               generate=retry,limit=1,deferred={original})
    assert calls==1 and original not in archive and held["states"]["待补读"]==1
    assert held["children"][-1]["failed_source"]==original
    gated=recovery.previews(held,book,admin_user,lambda:None)
    assert len(gated["held_notes"])==1 and len(gated["proposals"])==len(proofs)-1
    assert gated["submitted"]==0 and not m.ChangeSet.objects.exists()
    assert all(r["kind"]!="reading_lead" for r in gated["dependencies"].values())
    import d2_revisit
    held["preview"]=gated
    checked=recovery.audit_links(held,book,admin_user,lambda:None)
    assert checked["notes"]==checked["proofs"]==checked["withdrawals"]==1
    assert checked["restored"] and checked["exported"]==0
    from catalog.services.academic_reading import digest
    snapshot=digest(held)
    class Recheck(dict):
        def step(self,phase,key,fn,guard):
            assert phase=="revisit-held" and key not in self
            guard()
            self[key]=fn()
            return self[key]
        def put(self,k,v):
            assert k==digest(v) and self.setdefault(k,v)==v
    fresh=Recheck()
    def verdict(prompt,data,shape,cap):
        assert set(data["items"]["item1"])=={"statement","sentences"}
        assert len(data["focus"])==len(proofs)
        return dict(item1=dict(kind="方法论主张",voice="未明",stance="未明",support="需补语境",other=1))
    result=d2_revisit.review(book,plan,held,fresh,lambda:None,generate=verdict,limit=1)
    assert result["checked"]==result["held"]==result["calls"]==1 and result["accepted"]==0
    assert result["disagreements"]=={"kind":1,"context":1,"support":1}
    assert digest(held)==snapshot
    assert d2_revisit.review(book,plan,held,fresh,lambda:None)==dict(result,calls=0)
    cached=fresh[result["receipt"]]["groups"][0]["key"]
    fresh[cached]["item1"]["other"]=len(proofs)
    with pytest.raises(ValueError,match="bad_revisit"):
        d2_revisit.review(book,plan,held,fresh,lambda:None)
    archive[full["parent"]]={}
    with pytest.raises(ValueError,match="already_completed"):
        batch(1)


def test_output_limit_is_never_counted_as_an_exhaustive_read():
    from d2_recover import bounded,normalized
    assert bounded(3)["properties"]["units"]["maxItems"]==2
    unit={"facets":[],"evidence":[{"i":1}]}
    short=dict(status="有成果",review="",units=[unit],more=False)
    assert normalized(short)["status"]=="有成果"
    assert normalized(dict(short,more=True))["status"]=="待补读"
    assert normalized(dict(short,units=[unit,unit]))["status"]=="待补读"
    assert short["status"]=="有成果"
    with pytest.raises(ValueError):
        normalized(dict(short,more="no"))


def test_recovery_quotes_are_resolved_from_selected_source_fragments_only():
    from d2_recover import numbered,resolve
    focus=[[1,7,"如\n果下雨，调查延后。"],[2,8,"其他材料。"]]
    request,parts=numbered(dict(before="前文",after="后文",focus=focus))
    assert parts=={1:(1,"如\n果下雨，"),2:(1,"调查延后。"),3:(2,"其他材料。")}
    assert request["focus"][1]==[2,8,[[3,"其他材料。"]]]
    def resolved(**fields):
        return resolve({"units":[{"evidence":[dict(fields,role="qualifies")]}]},parts)["units"][0]["facets"][0]
    assert resolved(part=1,field="成立条件")==dict(field="成立条件",i=1,quote="如\n果下雨，")
    for bad in (False,True,0,4,"1"):
        with pytest.raises(ValueError,match="wrong_part"):
            resolved(part=bad,field="材料")
    with pytest.raises(ValueError,match="wrong_part"):
        resolved(part=1,field="材料",quote="其他材料。")


def test_pilot_limits_probe_to_one_edition_and_no_secondary_rerank(tmp_path):
    from d2_model_probe import Pilot,usage
    import json
    config=dict(kb=str(uuid4()),rerank="local")
    bindings={str(i):{"knowledge":str(i)} for i in range(628)}
    client=Pilot(config,bindings,lambda:None)
    def forbidden(*a,**kw):
        pytest.fail("should reject the request locally")
    client.session.request=forbidden
    try:
        payload=dict(query="控制",match_count=20,knowledge_ids=list(bindings),
                     keyword_threshold=0,vector_threshold=0,rerank=dict(enabled=False))
        for bad in (dict(knowledge_ids=list(bindings)[:-1]),dict(rerank=dict(enabled=True)),
                    dict(extra=True)):
            with pytest.raises(ValueError):
                client.request("POST","knowledge-search",json={**payload,**bad})
        with pytest.raises(ValueError):
            client.request("GET","other")
    finally:
        client.close()
    file=tmp_path/"cost.jsonl"
    file.write_text("old\n"+json.dumps(dict(ok=True,operation="rerank",tokens=None))+"\n")
    assert usage(file,4)==dict(rerank=1,rerank_unknown_tokens=1)


def test_same_sentence_conflicting_roles_require_further_review():
    from d2_recover import resolve
    raw={"units":[{"evidence":[dict(part=1,field="材料",role="supports"),
                                dict(part=2,field="整句",role="opposes")]}]}
    with pytest.raises(ValueError,match="conflicting_roles"):
        resolve(raw,{1:(1,"甲，"),2:(1,"乙。")})


def test_control_protocol_balances_statement_and_code_order():
    from d2_sanity import controls,check_pair,control_status
    rows=[[1,9,"调查的第一手材料。"],[2,10,"确定适当的分析单位。"]]
    refs={i:dict(id=str(i)) for i in (1,2)}
    cases=list(controls(dict(before="",focus=rows,after=""),refs))
    assert len(cases)==16
    base,flip,a,b=cases[:4]
    assert base["request"]==flip["request"]==a["request"]==b["request"]
    assert base["expected"]==list(reversed(cases[4]["expected"]))
    def labels(case):
        return case["shape"]["properties"]["item1"]["properties"]["support"]["enum"]
    assert labels(base)==list(reversed(labels(flip)))
    assert check_pair(a,dict(item1="A",item2="B"),refs)["both"]
    assert check_pair(b,dict(item1="B",item2="A"),refs)["both"]
    assert check_pair(b,dict(item1="B",item2="B"),refs)["correct"]==1
    with pytest.raises(ValueError):
        check_pair(a,dict(item1="A"),refs)
    assert control_status({})["contrast"]=="incomplete"
    totals={c["variant"]:dict(pairs=4,both=4) for c in cases}
    assert control_status(totals)==dict(complete=True,contrast="passed",
                                      semantic_acceptance=None,automatic_decisions_allowed=False)
    totals["binary"]["both"]=3
    assert control_status(totals)["contrast"]=="failed"


def test_four_way_panel_never_scores_first_readings_or_partial_questions():
    from d2_panel import STAMP,evaluate,aggregate
    from d2_four import ARMS,blind
    ref=dict(anchor="anchor",edition="e",revision="rev",segments=[dict(page_number=1,start=0,end=8)])
    row=dict(key="q",seal=STAMP,arms={a:["doc"] for a in ARMS},refs={"doc":ref})
    form=blind(row,STAMP)
    vote=deepcopy(form)
    vote.update(source="human",adjudicated=True,answerable=True)
    v=vote["candidates"][0]
    v.update(role="direct",source="human",relevance_grade=3,review_seconds=41,adjudicated=False,
             page_checked=True,quote_checked=True,conditions_checked=True,attribution_checked=True)
    with pytest.raises(ValueError):
        evaluate(row,form,vote)
    v["adjudicated"]=True
    scored=evaluate(row,form,vote)
    assert aggregate([scored],2)["scores"] is None
    scores=aggregate([scored],1)["scores"]
    assert list(sorted(scores))==list(ARMS) and scores["D"]["recall_at_20"]==1
    assert scores["A"]["precision_at_5"]==.2
    for bad in (dict(source="machine"),dict(anchor="changed"),dict(attribution_checked=False)):
        with pytest.raises(ValueError):
            evaluate(row,form,dict(vote,candidates=[dict(v,**bad)]))
    v.update(role="unrelated",relevance_grade=0)
    assert evaluate(row,form,vote)["status"]=="no_positive_in_pool"
    vote["answerable"]=False
    out=evaluate(row,form,vote)
    assert out["status"]=="negative_control" and out["answer_false_claim"] is None


def test_route_review_requires_adjudication_of_the_entire_frozen_pool(monkeypatch):
    import d2_four
    from d2_paired_queue import card
    from d2_route_panel import ARMS, judge, votes_for
    from d2_panel import aggregate
    ref=dict(anchor="one",edition="e",revision="rev",asset="a",checksum="sha",
             segments=[dict(page_number=1,start=0,end=8,content_hash="h")])
    row=dict(query="q",seal="index",arms={a:["first"] for a in d2_four.ARMS},deep=["first"],
             route={"top":["second","first"]},refs={"first":ref,"second":dict(ref,anchor="two")})
    with monkeypatch.context() as local:
        local.setattr(d2_four,"ARMS",ARMS)
        form=card(dict(row,arms=dict(row["arms"],D2=row["deep"],D3=row["route"]["top"])),
                  "q","trial",{"e":"stamp"})
    def check(vote):
        return judge(row,form,vote,"trial",{"e":"stamp"})
    assert len(form["candidates"])==2 and check(None) is None
    assert votes_for(None,None,"trial",{})=={}
    with pytest.raises(ValueError):
        votes_for(None,"../trial","trial",{})
    vote=deepcopy(form)
    vote.update(source="human",adjudicated=True,answerable=True)
    for v in vote["candidates"]:
        yes=v["anchor"]=="two"
        v.update(role="direct" if yes else "unrelated",source="human",relevance_grade=3 if yes else 0,
                 review_seconds=10,adjudicated=True,page_checked=True,quote_checked=True,
                 conditions_checked=True,attribution_checked=True)
    result=check(vote)
    assert aggregate([result],24,arms=ARMS)["scores"] is None
    scores=aggregate([result],1,arms=ARMS)["scores"]
    assert set(scores)==set(ARMS) and scores["D3"]["top3_direct"]==1 and scores["D2"]["top3_direct"]==0
    with pytest.raises(ValueError):
        check(dict(vote,candidates=vote["candidates"][:1]))
    for bad in (dict(source="machine"),dict(adjudicated=False),dict(checksum="unbound")):
        with pytest.raises(ValueError):
            check(dict(vote,candidates=[dict(v,**bad) for v in vote["candidates"]]))
    with pytest.raises(ValueError):
        judge(row,form,None,"other",{"e":"stamp"})
    assert tuple(d2_four.ARMS)==tuple("ABCD")


def test_model_input_controls_change_only_the_tested_channel():
    from d2_channel import exercises
    cases=list(exercises())
    assert len(cases)==8
    for i in range(0,8,2):
        first,second=cases[i:i+2]
        assert first[0]==second[0] and first[3]==second[3] and first[4]!=second[4]
        assert (first[1]!=second[1])==(i==0)
        assert (first[2]!=second[2])==(i!=0)
        assert all(v in first[3]["properties"][k]["enum"] for k,v in first[4].items())


def test_followup_uses_new_sentences_and_separates_two_factors():
    from d2_sanity import factorial,controls,matched_prompt
    rows=[[i,9,"这是原来的一段材料。"] for i in range(1,7)]
    data=dict(focus=rows,before="之前",after="之后")
    proofs={i:dict(id=str(i)) for i in range(1,7)}
    prior={x["sentence"] for x in controls(data,proofs)}
    initial=[c for c in controls(data,proofs) if c["variant"]=="baseline"]
    paired=list(matched_prompt(data,proofs))
    assert len(paired)==4
    for a,b in zip(initial,paired,strict=True):
        assert a["prompt"]!=b["prompt"]
        assert dict(a,prompt=b["prompt"],variant=b["variant"])==b
    cases=list(factorial(data,proofs))
    assert len(cases)==8 and {x["sentence"] for x in cases}=={2,5}
    assert not prior.intersection(x["sentence"] for x in cases)
    assert len(set(x["prompt"] for x in cases))==1
    for i in (0,4):
        long_full,long_support,short_full,short_support=cases[i:i+4]
        assert long_full["request"]==long_support["request"]
        assert short_full["request"]==short_support["request"]
        assert long_full["shape"]==short_full["shape"]
        assert long_support["shape"]==short_support["shape"]
        assert len(short_full["request"]["focus"])==1
        assert long_full["request"]["items"]==short_full["request"]["items"]
        assert long_full["request"]["focus"]==rows

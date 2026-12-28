"""Current public material and the historical assertion archive have different eligibility."""
from copy import deepcopy
from uuid import uuid4

import pytest
from rest_framework.exceptions import ValidationError

from catalog import models as m
from catalog.services.knowledge_public import assertion_data, page_data, validate_page_publication
from catalog.services.knowledge_core import export_page
from tests.test_academic_review import material as proposal_material, accept, submit


def claim(label):
    return m.Assertion.objects.create(text=label,status="published",
                                      origin={"human_confirmation_preserved":True})


def block(source,label):
    kind="assertion" if isinstance(source,m.Assertion) else "knowledge_page"
    return dict(id=str(uuid4()),type="analysis",text=label,references=[dict(type=kind,id=str(source.pk))])


def page(*blocks):
    return m.KnowledgePage.objects.create(slug=str(uuid4()),status="published",title="论证核对",body_blocks=list(blocks))


def titles(obj):
    return [b["text"] for b in page_data(obj,None)["blocks"]]


@pytest.mark.django_db
@pytest.mark.parametrize("state",["withdrawn","superseded"])
def test_three_hops_close_before_event_without_hiding_independent_blocks(admin_user,state):
    first=claim("原判断")
    other=claim("单独依据")
    source=page(block(first,"原页"))
    middle=page(block(source,"中间判断"))
    top=page(block(middle,"待失效段落"),block(other,"独立段落"))
    original=deepcopy(top.body_blocks)
    assert titles(top)==["待失效段落","独立段落"]
    validate_page_publication(top,admin_user)
    first.status=state
    first.save(update_fields=["status"])
    assert titles(source)==[] and titles(middle)==[]
    result=page_data(top,None)
    assert [r["text"] for r in result["blocks"]]==["独立段落"]
    assert [r["id"] for r in result["references"]]==[str(other.pk)]
    assert result["publication_scope"]["assertion_ids"]==[str(other.pk)]
    assert "待失效段落" not in str(export_page(top,None))
    with pytest.raises(ValidationError):
        validate_page_publication(top,admin_user)
    if state=="superseded":
        assert assertion_data(first,None)["text"]=="原判断"
    top.refresh_from_db()
    assert top.body_blocks==original and page_data(top,admin_user,draft=True)["blocks"]==original
    first.status="published"
    first.save(update_fields=["status"])
    assert titles(top)==["待失效段落","独立段落"]


@pytest.mark.django_db
def test_diamond_has_two_paths_and_a_cycle_certifies_neither(admin_user):
    source=page(block(claim("现行判断"),"原书"))
    left=page(block(source,"解释甲"))
    right=page(block(source,"解释乙"))
    pair=block(left,"对读")
    pair["references"].extend(block(right,"另一路")["references"])
    top=page(pair)
    assert titles(top)==["对读"]
    source.body_blocks.append(block(top,"循环论证"))
    source.save(update_fields=["body_blocks"])
    assert titles(top)==[] and titles(source)==["原书"]
    with pytest.raises(ValidationError):
        validate_page_publication(top,admin_user)
    assert len(page_data(source,admin_user,draft=True)["blocks"])==2


@pytest.mark.django_db
def test_public_reader_cannot_follow_a_draft_around_a_withdrawal(admin_user):
    first=claim("最初判断")
    live=page(block(first,"第一版"))
    top=page(block(live,"依赖初版的观点"))
    other=claim("正在编辑的判断")
    draft=block(other,"新稿")
    revision=m.EditorialRevision.objects.create(target_type="knowledge_page",target_id=live.pk,
        status="draft",revision=2,idempotency_key=str(uuid4()),created_by=admin_user,
        materialized_preview={"body_blocks":[draft]})
    assert titles(top)==["依赖初版的观点"]
    first.status="withdrawn"
    first.save(update_fields=["status"])
    assert titles(top)==[]
    assert page_data(live,admin_user,draft=True)["blocks"]==[draft]
    revision.refresh_from_db()
    assert revision.status=="draft" and revision.materialized_preview=={"body_blocks":[draft]}
    first.status="published"
    first.save(update_fields=["status"])
    other.status="withdrawn"
    other.save(update_fields=["status"])
    assert titles(top)==["依赖初版的观点"]


@pytest.mark.django_db
def test_empty_referenced_page_loses_its_evidentiary_role():
    source=page(block(claim("旧判断"),"解释"))
    dependent=page(block(source,"另文引用"))
    assert titles(dependent)==["另文引用"]
    source.body_blocks=[]
    source.save(update_fields=["body_blocks"])
    assert not titles(dependent)


def test_changeset_withdrawal_cascades_on_publication_not_on_proposal(proposal_material,admin_user):
    from catalog.services.academic_relations import submit_withdrawal
    from catalog.services.knowledge_core import page_content
    from catalog.services.knowledge_public import publish_page
    from catalog.services.knowledge_workspace import source_hash,sync_dependencies,block_dependency_state

    created=accept(submit(proposal_material,admin_user),admin_user)
    assert created["publication"]=="drafts_only" and len(created["saved"])==2
    statement=m.Assertion.objects.get()
    source=m.KnowledgePage.objects.get()
    original,initial=page_content(source)
    assert initial.status=="draft" and not source.body_blocks
    publish_page(source.pk,initial.pk,admin_user)
    source.refresh_from_db()
    statement.refresh_from_db()
    assert statement.status==source.status=="published" and len(titles(source))==1
    snapshot=deepcopy(source.body_blocks)
    first=page(block(source,"全书解释"))
    final=page(block(first,"专题中的论据"),block(claim("另一本书"),"其他论据"))
    for obj in (first,final):
        sync_dependencies(obj)
    assert titles(final)==["专题中的论据","其他论据"]
    candidate=submit_withdrawal(statement,admin_user,request_id=uuid4(),
        base_hash=source_hash("assertion",statement.pk),reason="发言人归属需要复核")
    assert len(accept(candidate,admin_user)["saved"])==2
    source.refresh_from_db()
    pending,revision=page_content(source)
    assert pending==[] and revision.status=="draft" and source.body_blocks==snapshot
    assert titles(final)==["专题中的论据","其他论据"]
    publish_page(source.pk,revision.pk,admin_user)
    statement.refresh_from_db()
    source.refresh_from_db()
    assert statement.status=="withdrawn" and statement.evidence.count()==2 and not source.body_blocks
    assert titles(first)==[] and titles(final)==["其他论据"]
    assert not block_dependency_state(final,final.body_blocks[0]["id"])["eligible"]
    assert block_dependency_state(final,final.body_blocks[1]["id"])["eligible"]
    initial.refresh_from_db()
    assert initial.materialized_preview["body_blocks"]==original

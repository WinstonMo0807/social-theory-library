import copy
from types import SimpleNamespace

import pytest

from catalog.services.retrieval import edition_bundle as eb
from catalog.services.academic_reading import digest
from .test_academic_reading import volume, guard


def setup_plan(missing=False):
    book = volume("甲 乙丙丁")
    book.source["text_hash"] = "rev-sha"
    info = dict(source=book.source, text_hash="rev-sha", expected=2, document="doc")
    entries = [["second",1,3 if missing else 2,5,"b",digest("丙丁" if missing else "乙丙丁"),"v"],
               ["first",1,0,1,"a",digest("甲"),"w"]]
    old = [dict(id="historical", position=[1,0,5], checksum=digest("甲 乙丙丁"), indexed=False)]
    return book,info,entries,old


def test_resegmentation_groups_source_order_without_confusing_spaces_and_lost_text():
    book,info,entries,old = setup_plan()
    p = eb.assemble(info,book,entries,old,guard,batch_size=1)
    assert p["source_complete"] and not p["upload_authorized"]
    assert p["historical"][0]["gaps"] == [[1,2]]
    assert p["counts"]["missing_text"] == 0 and p["counts"]["spaces"] == 1
    assert [b["rows"][0][0] for b in p["groups"]] == ["first","second"]
    assert p == eb.assemble(info,book,entries[::-1],old,guard,batch_size=1)
    p2 = eb.assemble(info,book,entries,old,guard,batch_size=2)
    assert len(p2["groups"]) == 1 and p2["info"]["document"] == p["info"]["document"]
    b2,i2,e2,h2 = setup_plan(True)
    q = eb.assemble(i2,b2,e2,h2,guard)
    assert q["counts"]["uncovered"] == 1 and q["counts"]["missing_text"] == 1
    assert not q["source_complete"]
    with pytest.raises(ValueError):
        eb.read_batch(q,lambda:info,lambda s:True,0,lambda v:v,guard)


def test_historical_overlap_can_never_hide_current_incomplete_rows():
    assert eb.role(False,False,None,None,None,"span","s") == "legacy"
    assert eb.role(True,True,"logical-node-v2","s",1,None,"s") == "current"
    for state in [(True,False,None,None,None,"span"),(False,False,"logical-node-v2","s",1,None),
                  (False,False,None,None,None,None),(True,True,"logical-node-v2","old",1,None)]:
        with pytest.raises(ValueError):
            eb.role(*state,"s")
    b,info,entries,old = setup_plan()
    for values in [entries[:1], [entries[0]]*2, [entries[1],["bad",1,2,5,"b","wrong","v"]]]:
        with pytest.raises(ValueError):
            eb.assemble(info,b,values,old,guard)
    assert eb.uncovered("甲乙丙丁",0,4,[(2,4),(0,3),(2,4)]) == []


def test_resume_rebinds_scope_revision_digest_and_order_before_and_after():
    b,i,e,h = setup_plan()
    plan = eb.assemble(i,b,e,h,guard)
    info = plan["info"]
    allow = lambda src: True
    same = lambda: info
    bind = lambda rows: list(rows)
    original = copy.deepcopy(plan)
    result = eb.read_batch(plan,same,allow,0,bind,guard)
    assert eb.read_batch(plan,same,allow,0,bind,guard) == result
    assert plan == original
    for current,scope,n,check in [
        (same,lambda s:False,0,bind),(same,allow,True,bind),(same,allow,1,bind),
        (iter([info,dict(info,publication="revoked")]).__next__,allow,0,bind),
        (same,allow,0,lambda rows:rows[::-1])]:
        with pytest.raises(ValueError):
            eb.read_batch(plan,current,scope,n,check,guard)
    def cancel():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        eb.read_batch(plan,same,allow,0,bind,cancel)
    plan["groups"][0]["rows"][0][4] = "another_anchor"
    with pytest.raises(ValueError):
        eb.read_batch(plan,same,allow,0,bind,guard)


def test_reject_failed_job_current_counts_alone_are_insufficient():
    item = dict(edition="e",work="w",asset="a",scope="s",revision="v",rev="r",access="public",kw=2,vec=2)
    state = SimpleNamespace(job_id=1,generation_id=2,source_type="edition",source_id="e",document_revision_id="r",
                            source_revision="v",indexed_access_status="public",error="",indexed_at=True,
                            coverage_verified_at=True,keyword_count=2,vector_count=2,expected_count=2,completed_count=2,
                            catalog_revision_id="p",indexed_text_checksum="t")
    job = SimpleNamespace(pk=1,job_type="discovery_index",status="succeeded",stats=dict(
        action="source",generation_id="2",projection_version=2,structure_id="00000000-0000-0000-0000-000000000001",
        source_type="edition",source_id="e",source_revision="v",documents=2))
    generation = SimpleNamespace(pk=2,config_snapshot={"embedding_artifact":"local"})
    assert eb.header(item,state,job,generation)["publication"] == "p"
    job.status = "failed"
    with pytest.raises(ValueError):
        eb.header(item,state,job,generation)

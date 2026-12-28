from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import context_changes as changes, context_retry as retry
from .test_context_reread import example,reply,scenario
from .test_ordered_compilation import oc,setup,bind


def failed(large=False):
    b,rows,record = scenario(large)
    request,extra = retry.rr.prepare(b,rows,record)
    marker = retry.receipt(request[0])
    ref = digest(marker)
    first = dict(record=record["id"],input=request[0],added={k:r["id"] for k,r in extra.items()},
                 state="incomplete",failure=ref)
    return b,rows,record,first,{ref:marker}


def test_recover_only_the_same_unfinished_input():
    b,rows,r,first,archive = failed()
    def fetch(k,*_):
        return archive[k]
    before,extra = retry.rr.prepare(b,rows,r)
    new,add = retry.prepare(b,rows,r,first,fetch)
    assert new[1:4]==before[1:4] and new[0]!=before[0] and extra==add
    assert before[-1]==770 and new[-1]==1200
    original = deepcopy(r)
    answer = reply(new,example(发言="被引学者"),example(依据=["2"]),example(发言="被引学者"))
    archive[new[0]] = answer
    result = retry.bind(b,rows,r,first,answer,fetch)
    unit, = result["entries"]
    assert unit["unit"]["voice"]=="未明" and unit["unit"]["approval"]=="unreviewed"
    assert unit["unit"]["retry_of"]==before[0]
    assert not any(unit["unit"][k] for k in ("speaker_verified","publication_eligible","retrieval_eligible"))
    assert result["holds"]==[[1,"codes"],[2,"repeated"]]
    assert set([first["failure"],first["input"],r["id"],new[0],digest(answer)])<=set(result["dependencies"])
    current = dict(retry.identity(first,new),state="compared",response=digest(answer),comparison=result["id"])
    assert retry.reopen(b,rows,r,first,current,fetch)==result
    for revoked in [*result["dependencies"],result["id"]]:
        with pytest.raises(ValueError):
            retry.reopen(b,rows,r,first,current,fetch,withdrawn=[revoked])
    for field in ("input","comparison","failure_of_first","record","first","added","state","response"):
        with pytest.raises(ValueError):
            retry.reopen(b,rows,r,first,dict(current,**{field:"other"}),fetch)
    with pytest.raises(ValueError,match="wrong_reply"):
        retry.bind(b,rows,r,first,reply(before,example()),fetch)
    with pytest.raises(ValueError,match="wrong_reply"):
        retry.rr.bind(b,rows,r,answer)
    assert r==original


def test_no_extra_generations_or_silent_failures():
    b,rows,r,first,archive = failed()
    for bad in (dict(first,state="compared"),dict(first,state="pending"),dict(first,failure="wrong")):
        with pytest.raises(ValueError):
            retry.prepare(b,rows,r,bad,archive.get)
    with pytest.raises(ValueError):
        retry.prepare(b,rows,r,first,lambda _: {})
    new,_ = retry.prepare(b,rows,r,first,archive.get)
    base = retry.identity(first,new)
    marker = retry.failure(new[0])
    archive[digest(marker)] = marker
    pending = dict(base,state="pending")
    second = dict(base,state="incomplete",failure=digest(marker))
    for row in (pending,second):
        assert retry.reopen(b,rows,r,first,row,archive.get) is None
        with pytest.raises(ValueError):
            retry.reopen(b,rows,r,first,dict(row,comparison="unexpected"),archive.get)
    with pytest.raises(ValueError):
        retry.reopen(b,rows,r,first,second,archive.get,withdrawn=[digest(marker)])
    b,rows,r,first,archive = failed(True)
    with pytest.raises(ValueError,match="limit_exhausted"):
        retry.prepare(b,rows,r,first,archive.get)


def test_distinguish_shared_excerpt_from_shared_argument():
    b,rows,packet,unit = setup()
    before = bind(b,rows,packet,unit)
    after = bind(b,rows,packet,dict(unit,依据=["1"],限定=["2"],举例=[],发言="被引学者",范围="",语气="不确定"))
    records = changes.excerpts(b,before,after)
    assert len(records)==3
    assert [r["flags"] for r in records]==[["归属","范围","用法"],["归属","范围","用法"],["选段"]]
    assert records[0]["before"][0]["role"]=="qualifies" and records[0]["after"][0]["role"]=="supports"
    assert len([s for s in records if len(s["ref"]["segments"])>1])==1
    for query in ("归属","范围","用法","选段"):
        assert changes.choose("#补读核引 "+query,records,"compared")
    assert not changes.choose("#补读核引 多稿",records,"compared")
    assert not changes.excerpts(b,before,None)
    assert changes.choose("#补读核引 重试",[],"incomplete")
    for key,value in (("owner","someone"),("publication_eligible",True),("speaker_verified",True)):
        invalid = deepcopy(before)
        invalid["entries"][0]["unit"][key] = value
        with pytest.raises(ValueError):
            changes.excerpts(b,invalid,after)
    with pytest.raises(ValueError):
        changes.choose("#补读核引 其他",records,"compared")


def test_no_ordinal_matching_or_reduction_to_majority():
    b,rows,packet,unit = setup()
    other = dict(unit,发言="被引学者")
    before = bind(b,rows,packet,unit,other)
    after = bind(b,rows,packet,other,unit)
    result = changes.excerpts(b,before,after)
    assert len(result)==3 and all(group["flags"]==["多稿"] for group in result)
    assert all(len(group["before"])==len(group["after"])==2 for group in result)
    assert changes.choose("#补读核引 多稿",result,"compared")
    assert not changes.choose("#补读核引 归属",result,"compared")

from copy import deepcopy
import pytest

from catalog.services.retrieval import chapter_supplement as more
from .test_chapter_lookups import prepare,source,lookup,look,guard


def two_readings():
    both=source(prepare(["家庭劳作需要协作。"]),repeat=True)
    target=prepare(["所谓家庭劳作，仅在本地适用。"],edition="target",work="z")
    a,b=both.origins.values()
    first=look.Index([a],[])
    second=look.Index([b],[])
    return both,target,a,b,lookup(target,first),lookup(target,second)


def test_independent_appends_match_joint_scan_and_keep_distinct_interpretations():
    both,target,a,b,(base,left),(delta,right)=two_readings()
    original=deepcopy(base)
    merged=more.combine(base,delta,[b.unit["id"]])
    assert base==original
    results=list(look.rebound(*target,both,merged,guard))
    assert len(results)==len(left)+len(right)>0
    assert results==lookup(target,both)[1]
    assert {n["origin"] for n,_ in results}=={a.unit["id"],b.unit["id"]}
    assert merged["counts"]==lookup(target,both)[0]["counts"]
    for node,_ in results:
        assert not node["speaker_verified"] and not node["retrieval_eligible"]
    unchanged=more.graph(both,target[0],results)
    kept=more.graph(both,target[0],results,withdrawn=[a.unit["id"]])
    assert all((n["id"] in kept.nodes)==(n["origin"]==b.unit["id"]) for n,_ in results)
    subject,=a.view.graph.collection(kind="引据")
    for off in (subject["id"],a.unit["model"],target[0].source["rev"]):
        view=more.graph(both,target[0],results,withdrawn=[off])
        assert not view.collection(kind="reading_comparison")
    assert more.graph(both,target[0],results).nodes==unchanged.nodes


def test_stale_or_mixed_inputs_are_not_combined():
    _,_,a,b,(base,_),(delta,_)=two_readings()
    for wrong in [dict(delta,atlas="other"),dict(delta,snapshot="other"),
                  dict(delta,counts={"lines":10})]:
        with pytest.raises(ValueError,match="changed_target"):
            more.combine(base,wrong,[b.unit["id"]])
    for uids in [[],[a.unit["id"]],[b.unit["id"]]*2]:
        with pytest.raises(ValueError):
            more.combine(base,delta,uids)
    with pytest.raises(ValueError,match="mixed_batches"):
        more.combine(base,base,[b.unit["id"]])
    duplicate=deepcopy(delta)
    group,=duplicate["by_origin"].values()
    group.append(group[0])
    with pytest.raises(ValueError,match="mixed_batches"):
        more.combine(base,duplicate,[b.unit["id"]])


@pytest.mark.parametrize("query,expected",[
    ("#新增 #近读 劳作  条件",(True,"focused","劳作  条件")),
    ("#近读 #新增",(True,"focused","")),
    ("#近读",(False,"focused","")),
    ("#同分句 #新增",(True,"same_clause","")),
    ("#同分句 #近读",(False,"focused","")),
    ("#新增",(True,"all","")),
    ("#新增条目",(False,"all","#新增条目")),
    ("理论 #近读",(False,"all","理论 #近读"))])
def test_filter_prefix_keeps_the_question(query,expected):
    assert more.filters(query)==expected


def test_cue_must_be_the_bound_location_and_repeat_does_not_create_authority():
    known=[dict(term="家庭劳作",kind="concept",trust="verified")]
    index=source(prepare(["家庭劳作需要协作。"]),known=known)
    origin,=index.origins.values()
    for text,phrase,close,focused in [
        ("所谓家庭劳作涉及协作。","家庭劳作",True,True),
        ("所谓家庭劳作需要解释。","家庭劳作需要",True,False),
        ("所谓其他，所谓家庭劳作涉及协作。","家庭劳作",False,False),
        ("所谓其他，家庭劳作涉及协作。","家庭劳作",False,False),
    ]:
        target=prepare([text],edition="other",work="w2")
        _,pairs=lookup(target,index)
        matches=[(n,p) for n,p in pairs if n["cue"]=="definition"]
        (node,refs),=matches
        assert "".join(target[0].verify(refs["other"]))==phrase
        assert node["listed"]==(phrase=="家庭劳作")
        near,same,focus=more.neighborhood(origin,target[0],matches)
        assert not near and bool(same)==close and focus==focused
        assert all(n["meaning"]=="unverified" and not n["retrieval_eligible"] for n,p in matches)


def test_short_unlisted_match_alone_keeps_full_browse_but_not_focus():
    index=source(prepare(["家庭劳作需要协作。"]))
    origin,=index.origins.values()
    target=prepare(["所谓家庭劳作的范围。"],edition="other",work="w2")
    _,pairs=lookup(target,index)
    assert pairs
    near,same,focus=more.neighborhood(origin,target[0],pairs)
    assert "definition" in same and not focus and not near
    detail=(near,same,focus)
    assert more.include("all",detail) and more.include("same_clause",detail)
    assert not more.include("focused",detail)
    with pytest.raises(ValueError):
        more.include("unknown",detail)
    fake=deepcopy(pairs[0])
    fake[0]["origin"]="wrong"
    with pytest.raises(ValueError,match="mixed_evidence"):
        more.neighborhood(origin,target[0],[pairs[0],fake])


def test_an_increment_without_matches_retains_prior_results():
    both,target,_,b,(base,pairs),(delta,_)=two_readings()
    blank=dict(delta,counts={"lines":delta["counts"]["lines"]},by_origin={})
    merged=more.combine(base,blank,[b.unit["id"]])
    assert list(look.rebound(*target,both,merged,guard))==pairs

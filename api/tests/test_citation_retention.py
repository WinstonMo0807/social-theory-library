from copy import deepcopy
from unittest.mock import patch
import pytest

from catalog.services.research.citation_retention import Retention
from catalog.services.research.result_readings import ResultReadings
from .test_result_readings import case,guard


def ready(case):
    graph,state,actor,g,view,support,limit,lookup=case
    v=view()
    return Retention(ResultReadings(actor,g,v,graph,guard)),v,support,limit


def test_support_can_remain_after_losing_its_qualification(case):
    audit,v,s,q=ready(case)
    original=deepcopy(v.documents)
    result,stages=audit.trace(dict(refs=v.documents,final=[s]),([s,q,s],[s]))
    assert result["initial"]["full"]==1
    assert result["final"]["full"]==0 and result["final"]["support_missing_condition"]==1
    assert result["loss"]["early"]==result["loss"]["same_support_lost_condition"]==1
    assert stages["initial"]=={s,q} and stages["final"]=={s}
    assert result["outside"]==dict(questions=1,excerpts=1,drafts=1)
    assert v.documents==original
    late,_=audit.trace(dict(refs=v.documents,final=[q]),([s,q],[s,q]))
    assert late["final"]["condition_without_support"]==1 and late["loss"]["late"]==1
    assert late["loss"]["same_support_lost_condition"]==0
    returned,_=audit.trace(dict(refs=v.documents,final=[s,q]),([s,q],[s]))
    assert returned["loss"]["bypass"]==1 and returned["loss"]["exits"]==0
    assert returned["outside"]["questions"]==0


def test_a_held_source_invalidates_its_working_view(case):
    audit,v,s,q=ready(case)
    state=case[1]
    state[:]=["pending",{q}]
    with pytest.raises(ValueError):
        audit.trace(dict(refs=v.documents,final=[s]),([s,q],[s]))


def test_distinguish_shared_evidence_from_shared_meaning(case):
    audit,v,s,q=ready(case)
    audit.evidence["another"]={s:"illustrates",q:"supports"}
    audit.uses[s].add("another")
    audit.uses[q].add("another")
    stats=audit.checkpoint({s})
    assert stats["drafts"]==2 and stats["distinct"]==1 and stats["support"]==1
    assert stats["support_missing_condition"]==stats["missing_supports"]==1
    loss=audit.loss({s,q},{s},{s})
    assert loss["early"]==1 and loss["full_lost"]==2 and loss["same_support_lost_condition"]==1


@pytest.mark.parametrize("defect",["missing","stale","crossed","dup","edited_role","wrong_version","unbound"])
def test_raw_pool_or_recheck_mismatch_rejected(case,defect):
    audit,v,s,q=ready(case)
    refs=deepcopy(v.documents)
    reply=audit.engine.resolve({s:v.documents[s]})
    if defect=="missing":
        del reply["originals"][q]
    if defect=="stale":
        refs[q]["revision"]="old"
    if defect=="crossed":
        refs[s]=refs[q]
    if defect=="edited_role":
        reply["units"][0]["evidence"][1]["role"]="supports"
    if defect=="wrong_version":
        reply["units"][0]["version"]="old"
    rank=[s,s] if defect=="dup" else [s]
    raw=[s,q,"unknown"] if defect=="unbound" else [s,q]
    with patch.object(audit.engine,"resolve",return_value=reply),pytest.raises(ValueError):
        audit.trace(dict(refs=refs,final=rank),(raw,[s]))


def test_no_splicing_of_fragments(case):
    audit,v,s,q=ready(case)
    loc=deepcopy(v.documents[s])
    seg=loc["segments"][0]
    assert seg["end"]-seg["start"]>=2
    refs={"a":dict(loc,segments=[dict(seg,end=seg["start"]+1)]),
          "b":dict(loc,segments=[dict(seg,start=seg["start"]+1)])}
    assert audit.visible(refs,["a","b"])==set()

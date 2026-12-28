from types import SimpleNamespace
import pytest

from catalog.services import discovery_inference,discovery_projection
from catalog.services.retrieval import locators
from catalog.services.retrieval import edition_question as route


def test_book_title_is_not_removed_from_own_question():
    text="《一》与《二》对解释范围的限定有何差异？"
    assert route.Question(text).recall_text==text
    assert route.Question(text,"三").original==text
    assert route.Question(text,"三").recall_text.endswith(text)
    for value in (None,""," "):
        with pytest.raises(ValueError):
            route.Question(value)


@pytest.mark.parametrize("failure",["short","bool","repeated","truncated","over","negative"])
def test_one_complete_ranking_or_error(failure):
    values={"short":[0],"bool":[True,0],"repeated":[1,1],"negative":[0,-1]}.get(failure,[1,0])
    data=dict(results=[dict(index=x) for x in values],query_truncated=failure=="truncated",
              windows_executed=33 if failure=="over" else 2)
    with pytest.raises(ValueError):
        route.ordered(["passage","footnote"],data)


@pytest.mark.parametrize("issue",["none","unauthorized","withdrawn","stale","invalid","revoked"])
def test_one_cue_one_embedding_and_no_second_fusion(monkeypatch,issue):
    log=[]
    q=route.Question("对《甲》的批评有哪些？","乙")
    g=SimpleNamespace(config_snapshot={"reranker_artifact":"local"})
    rows=[dict(id=str(i),text="原文"+str(i),source_revision="r") for i in (1,2)]
    def scope(*args):
        if issue=="unauthorized" or (issue=="withdrawn" and "search" in log):
            raise PermissionError
        return ("actor",["public"],{})
    def score(text,documents,**kwargs):
        log.append("model")
        assert text==q.original and documents==["原文1","原文2"] and kwargs["window_budget"]==32
        return dict(results=[dict(index=1),dict(index=0)],windows_executed=2)
    def verify(*args,**kwargs):
        return [dict(r,text="other") for r in rows] if issue=="stale" else rows
    def encode(text):
        log.append("encode")
        assert text==q.recall_text
        return [0.1]*384
    def recall(*args,**kwargs):
        log.append("search")
        assert args[5]==q.recall_text and kwargs["limit"]==32 and kwargs["mode"]=="hybrid"
        return rows
    monkeypatch.setattr(route,"scope_check",scope)
    monkeypatch.setattr(route,"search",recall)
    monkeypatch.setattr(discovery_inference,"rerank",score)
    monkeypatch.setattr(discovery_projection,"validate_discovery_results",verify)
    monkeypatch.setattr(locators,"attach_locators",lambda seq:[dict(v,anchor_id="a"+v["id"]) for v in seq])
    monkeypatch.setattr(locators,"current_source_locators",lambda seq,access:{} if issue=="revoked" else
                        {v["anchor_id"]:dict(exact=v["text"]) for v in seq})
    def exercise():
        return route.retrieve(q,None,[],{},g,lambda:None,None,encode,limit=33 if issue=="invalid" else 1)
    if issue=="none":
        assert exercise()==[dict(rows[1],anchor_id="a2")]
    else:
        with pytest.raises((PermissionError,ValueError)):
            exercise()
    assert log==([] if issue in ("unauthorized","invalid") else
                 ["encode","search"] if issue=="withdrawn" else ["encode","search","model"])

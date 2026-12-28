from types import SimpleNamespace
import pytest

from catalog.services.research import reading_markers as marks,marker_comparison as comparison
from .test_ordered_compilation import setup,bind
from .test_continuous_reading import answer


def forms():
    return SimpleNamespace(lexicon="forms",people=set(),ambiguous=set())


def test_lexical_cut_is_reused_across_claims_and_not_corroboration():
    b,rows,p,one = setup()
    other = dict(one,释义="还需观察其他聚落。",限定=[],举例=[])
    record = bind(b,rows,p,one,other)
    req,_,_ = marks.prepare(b,record)
    raw = answer(req,dict(发言处=[],限定处=["只有档案齐备"]))
    result = marks.bind(b,record,raw)
    report = comparison.matching(b,record,forms(),result)
    cue, = report["cues"].values()
    assert len(cue["sources"])==2 and cue["kind"]=="condition"
    assert b.verify(cue["ref"])==["只有档案齐备"]
    assert [row[1] for row in cue["uses"]]==["overlap","same_sentence"]
    assert not any(report[k] for k in ("publication_eligible","retrieval_eligible","speaker_verified"))
    for revoked in (result["id"],cue["ref"]["id"],"forms",next(iter(report["cues"]))):
        with pytest.raises(ValueError):
            comparison.matching(b,record,forms(),result,withdrawn=[revoked])
    with pytest.raises(ValueError):
        comparison.matching(b,bind(b,rows,p,one),forms(),result)


def test_role_and_denied_utterance_remain_provisional():
    text = "我并未提出这一观点。"
    k,a,b,category,issues = next(comparison.spans(text,forms()))
    assert k=="speech" and text[a:b]=="我并未提出" and "denied" in issues
    assert not list(comparison.spans("第五章讨论聚落分类。",forms()))

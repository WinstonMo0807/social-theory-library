from types import SimpleNamespace
from unittest.mock import patch

from catalog.services.intelligence_claim_recheck import review_targets
from catalog.services.intelligence_source_spans import can_partition_ungrounded


def source(start, text):
    return {"page_number":1,"start":start,"end":start+len(text),"exact":text}


def test_names_and_comparisons_inside_already_used_source_are_still_checked():
    s = source(0,"甲学者指出，这里的关系与另一处相反。")
    claim = {"text":"关系有别。","claimant":"甲学者","evidence":[s]}
    artifact = SimpleNamespace(output={"assertions":[claim]})
    draft = {"text":"关系有别。","unresolved_names":[], "evidence":[{"stance":"supports","segments":[s]}]}
    _, targets = review_targets(artifact,{"s0":s},["s0"],[(artifact,draft,{})],{"n0":"甲学者"})
    assert any(t.get("check_name")=="甲学者" and t.get("upstream")==0 for t in targets)
    assert any(t.get("check_comparison") and t.get("check_speaker") for t in targets)


def test_unmapped_source_survives_and_same_text_at_different_offsets_cannot_cover_it():
    first,second=source(0,"馆内有文献。"),source(30,"馆内有文献。")
    artifact=SimpleNamespace(output={"assertions":[{"text":"有文献。","evidence":[second]}]})
    draft={"text":"有文献。","unresolved_names":[], "evidence":[{"stance":"supports","segments":[first]}]}
    _,targets=review_targets(artifact,{"s0":first,"s1":second},["s0","s1"],[(artifact,draft,{})],{})
    assert targets==[{"upstream":0,"hint":"有文献。","focus":["s1"],"prior":[],"check_name":""}]


def test_replan_small_failed_batch_at_two_distinct_original_passages():
    assert can_partition_ungrounded([{"text":"上"*120+"。"+"下"*120}])
    assert can_partition_ungrounded([{"text":"上"*100},{"text":"下"*100}])
    assert not can_partition_ungrounded([{"text":"单"*80}])
    assert not can_partition_ungrounded([{"text":"。" }])


def test_two_claims_sharing_a_citation_require_separate_correspondence():
    s = source(0, "同一段落记录两项观察。")
    observed = [{"text": text, "evidence": [s]} for text in ["第一项观察。", "第二项观察。"]]
    artifact = SimpleNamespace(output={"assertions": observed})
    draft = {"text": observed[0]["text"], "unresolved_names": [], "evidence": [{"stance": "supports", "segments": [s]}]}
    _, targets = review_targets(artifact, {"s0": s}, ["s0"], [(artifact, draft, {})], {})
    assert [t["upstream"] for t in targets if "upstream" in t] == [1]
    assert any(t.get("check_comparison") for t in targets)


def test_automatic_review_holds_missing_duplicate_and_misattributed_decisions():
    from catalog.services.intelligence_claim_recheck import recheck
    s=source(0,"甲学者指出，这里的关系与另一处相反。")
    old={"text":"有差别。","unresolved_names":[],"evidence":[{"stance":"supports","segments":[s]}]}
    a=SimpleNamespace(pk="window",output_hash="hash",output={"assertions":[]})
    from ingestion.services.ai_client import AIConfiguration
    import dataclasses
    config=AIConfiguration(**{f.name: 1200 if f.name=="max_output_tokens" else None for f in dataclasses.fields(AIConfiguration)})
    d={"id":"t0","focus":"s0","action":"keep","existing":"p0"}
    for decisions in [[],[d,d],[d]]:
        with patch("catalog.services.intelligence._model_artifact",return_value=SimpleNamespace(pk="read",output={"claims":decisions})), patch("catalog.services.intelligence_claim_recheck.fits_input",return_value=True):
            updates,receipts=recheck(SimpleNamespace(),a,config,None,{"revision":"r","sources":{"s0":s["exact"]}},{"s0":s},["s0"],{"n0":"甲学者"},[(a,old,{})])
        assert updates==[(a,old,{})]
        assert receipts[0]["status"]=="unresolved" and receipts[0]["reason"]


def test_keyed_recheck_requires_every_target_and_only_its_own_proposals():
    import pytest
    from catalog.services.intelligence_claim_recheck import _keyed_decisions, keyed_schema
    from ingestion.services.ai_client import AIInvalidOutput

    targets = {"t0": {"focus": ["s0"], "prior": ["p2"]}, "t1": {"focus": ["s1"], "prior": []}}
    schema = keyed_schema(targets, ["s0", "s1"], {})
    assert schema["required"] == ["t0", "t1"] and not schema["additionalProperties"]
    short, correction = schema["properties"]["t0"]["anyOf"]
    assert short["properties"]["action"]["enum"] == ["unclear", "absent", "keep:p2"]
    assert correction["properties"]["action"]["enum"] == ["add", "fix:p2"]
    assert correction["properties"]["focus"]["enum"] == ["s0"]
    assert "cites" in correction["required"] and "voice" in correction["required"]
    assert "keep:p2" not in schema["properties"]["t1"]["anyOf"][0]["properties"]["action"]["enum"]
    reply = {"t1": {"action": "unclear", "focus": "s1"}, "t0": {"action": "keep:p2", "focus": "s0"}}
    assert [(row["id"], row["existing"]) for row in _keyed_decisions(reply, targets)] == [("t0", "p2"), ("t1", "NONE")]
    with pytest.raises(AIInvalidOutput):
        _keyed_decisions({"t0": reply["t0"]}, targets)


def test_comparison_options_only_offer_a_missing_modifier_from_direct_evidence():
    from catalog.services.intelligence_claim_comparison import comparison_options

    sentence = "Contrary to the first survey, the second site reported a decline."
    draft = {"text":"第二处地点出现下降。","conditions":{},
             "evidence":[{"stance":"supports","segments":[source(0,sentence)]}]}
    assert comparison_options(draft) == {"c0":{"evidence":"e0","phrase":"Contrary to the first survey","sentence":sentence}}
    assert not comparison_options({**draft,"conditions":{"scope":"与第一次调查相反"}})
    assert not comparison_options({**draft,"evidence":[{"stance":"context","segments":[source(0,sentence)]}]})


def test_single_speaker_retry_excludes_unmentioned_and_multilevel_cases():
    from catalog.services.intelligence_claim_role import contradictory_role, repair_role

    item = {"text": "甲说这里的情况相反。", "focus": "s0", "cites": ["s0"],
            "voice": "reports", "outer": "AUTHOR", "inner": "n1", "condition": ""}
    assert contradictory_role(item)
    assert not contradictory_role({**item, "voice": "reports", "outer": "n1", "inner": "NONE"})
    no_speaker = {"s0": source(0, "这里的情况相反。")}
    assert repair_role(None, None, None, item, {"n0":"甲学者"}, no_speaker) == (None, None)
    two_speakers = {"s0": source(0, "乙学者转述甲学者的原话。")}
    assert repair_role(None, None, None, item, {"n0":"甲学者", "n1":"乙学者"}, two_speakers) == (None, None)


def test_a_named_reporting_clause_is_not_a_plain_author_claim():
    from catalog.services.intelligence_claim_role import names_a_speaker

    assert names_a_speaker("某学者曾区分两种类型，他认为两者有关。", "某学者")
    assert names_a_speaker("某\n学者教授就认为情况有别。", "某学者")
    assert not names_a_speaker("书中提到某学者。作者认为这次调查需要扩大。", "某学者")


def test_ongoing_change_cannot_come_from_a_different_verb_or_context():
    from catalog.services.intelligence_claim_modality import ongoing_sources

    draft = {"text":"这个组织已经形成。", "expression":"author_claim", "evidence":[
        {"stance":"supports","segments":[source(4,"这个组织正\n在形成。")]},
        {"stance":"context","segments":[source(45,"对照组也在逐步形成。")]},
        {"stance":"supports","segments":[source(80,"这里正在转向另一种制度。")]}]}
    assert [s["start"] for s in ongoing_sources(draft).values()] == [4]
    assert not ongoing_sources({**draft,"unresolved_names":["研究者"]})
    assert not ongoing_sources({**draft,"text":"这个组织可能形成。"})

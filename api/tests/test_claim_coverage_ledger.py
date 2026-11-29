from types import SimpleNamespace

from catalog.services.intelligence_claim_coverage import coverage_ledger


def test_only_unchanged_text_with_complete_same_stance_source_has_literal_match():
    def segment(left, text):
        return dict(page_number=1, start=left, end=left+len(text), exact=text)
    def original(text, start=0, quote="甲乙丙丁"):
        return dict(text=text, evidence=[dict(**segment(start, quote), stance="supports")])
    artifact = SimpleNamespace(pk="w", output_hash="h", output={"assertions":[
        original("甲说"), original("乙说"), original("另段", 12), original("异文", 0, "其他文字")]})
    def candidate(id, text, group, segments):
        return dict(id=id, source_artifact_id="w", payload=dict(text=text,evidence=[
            dict(stance=group, segments=segments)]))
    proposals = [candidate("p", "甲说", "supports", [segment(0,"甲乙"),segment(2,"丙丁")]),
                 candidate("q","另段","context",[segment(12,"甲乙丙丁")])]
    rows=coverage_ledger([artifact],proposals)
    assert [row["status"] for row in rows] == ["same_text_and_evidence","overlap_requires_review","unmapped","unmapped"]
    assert [row["assertion_index"] for row in rows] == list(range(4))
    assert rows[0]["literal_candidate_ids"] == ["p"] and rows[1]["related_candidate_ids"] == ["p"]
    proposals[0]["payload"]["evidence"][0]["segments"].pop()
    assert coverage_ledger([artifact],proposals)[0]["status"] == "overlap_requires_review"

from pathlib import Path
from types import SimpleNamespace

import pytest

from .test_scan_page_desk import sample


@pytest.fixture
def ui(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import selection_desk
    return selection_desk


def test_same_text_different_sources_other_evidence_and_reuse(ui,sample):
    view = sample[0]
    checks = []
    def resolve(proof):
        checks.append(proof["id"])
        return dict(proof=proof["id"],source_status="available")
    def read(a,b,held=False):
        ref = view.book.evidence([(1,a,b)])
        return ui.inspect(view,SimpleNamespace(allows=lambda r:not held or r["segments"][0]["page_number"]!=2),
                          ref,resolve,lambda:None)
    assert read(0,2)["drafts"]==[]
    assert read(3,4,True)["drafts"]==[]
    checks.clear()
    result = read(3,4)
    assert len(checks)==len(set(checks))==3
    assert result["publication"] is False and result["academicAcceptance"] is None
    a,b = result["drafts"]
    assert a["id"]!=b["id"] and a["evidence"][0]["role"]!=b["evidence"][0]["role"]
    assert a["evidence"][0]["pieces"]==b["evidence"][0]["pieces"]
    source,other = a["evidence"]
    assert source["relation"]=="选区在引文内"
    assert source["pieces"][0]["text"]=="甲方" and source["pieces"][0]["start"]==3
    assert other["relation"]=="同稿其他引据" and other["pieces"][0]["target"]["page"]==2
    assert read(3,5)["drafts"][0]["evidence"][0]["relation"]=="与所选文字相同"


@pytest.mark.parametrize("fault",["withdrawn","changed"])
def test_unavailable_support_or_limit_never_shown(ui,sample,fault):
    view = sample[0]
    def resolve(p):
        hidden = p["segments"][0]["page_number"]==2
        return dict(proof="x" if hidden and fault=="changed" else p["id"],
                    source_status="old" if hidden and fault=="withdrawn" else "available")
    with pytest.raises(ValueError,match="wrong_reader_ref"):
        ui.inspect(view,SimpleNamespace(allows=lambda r:True),view.book.evidence([(1,3,4)]),resolve,lambda:None)


@pytest.mark.parametrize("bad",[
    {"op":"researchDesk","selectionUses":{"index":2,"id":"candidate","study":"new"}},
    {"op":"researchDesk","selectionUses":{},"supplement":{}},
    {"op":"researchDesk","selectionUses":{},"decision":"publish"},
    {"op":"researchDesk","selectionUses":{},"discourse":True},
    {"op":"researchDesk","selectionUses":None}])
def test_masked_request_and_other_actions_rejected_before_archive_access(ui,bad):
    with pytest.raises(ValueError,match="invalid_seed|invalid_request"):
        ui.open_selection(None,bad)

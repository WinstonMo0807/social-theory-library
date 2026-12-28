from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def audit(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from scholar import reading_cautions
    return reading_cautions


def sample():
    link = SimpleNamespace(record="r",edition="e",needs_scope=True,needs_context=True)
    roles = dict(retrieval_eligible=False,publication_eligible=False)
    voice = dict(record="r",hold=False,voice="未明",reasons=["interview"],**roles)
    node = dict(record="r",edition="e",approval="unreviewed",speaker_verified=False,
                tags=["blank"],hits=[dict(where="selected"),dict(where="partial")],**roles)
    return link,voice,node


def test_marks_describe_a_draft_and_do_not_decide_authorship(audit):
    link,voice,node = sample()
    saved = deepcopy((link,voice,node))
    assert audit.inspect_unit(link,voice,node)=={"speaker_conflict","empty_scope","revisit","scope_outside"}
    assert saved==(link,voice,node)
    voice["reasons"] = ["body"]
    node.update(tags=["written","full"],hits=[])
    link.needs_scope = link.needs_context = False
    assert audit.inspect_unit(link,voice,node)=={"filled_to_limit"}


@pytest.mark.parametrize("field,value", [("speaker_verified",True),("edition","foreign"),("record","other"),
    ("approval","confirmed"),("publication_eligible",True),("retrieval_eligible",True),
    ("tags",[]),("tags",["blank","written"]),("tags",["written"])])
def test_reject_unrelated_or_approved_findings(audit,field,value):
    link,voice,node = sample()
    node[field] = value
    with pytest.raises(ValueError,match="unbound_warning"):
        audit.inspect_unit(link,voice,node)


def row(uid="u",role="supports"):
    return dict(unit=uid,state="machine_draft",version="one",evidence=[dict(excerpt="p",role=role)])


def test_shared_proof_and_repeated_draft_do_not_inflate_review_counts(audit):
    data = {"1":[row(),row("v","qualifies")],"2":[row()],"3":[]}
    saved = deepcopy(data)
    result = audit.report(data,{"u":{"speaker_conflict","revisit"},"v":set()})
    assert result["unique_excerpts"]==result["different_roles"]==1 and result["excerpts"]==2
    assert result["uses"]==result["questions"]==3 and result["drafts"]==result["nonempty"]==2
    assert result["any_flag"]==2 and result["all_flagged"]==result["flagged_drafts"]==1
    assert result["by_use"]["speaker_conflict"]==2 and result["by_draft"]["speaker_conflict"]==1
    assert result["questions_revisit"]==2 and data==saved


@pytest.mark.parametrize("case",["unknown","double","role","version","approved","empty"])
def test_never_borrow_a_warning_from_another_version(audit,case):
    data = {"1":[row()],"2":[row()]}
    target = data["2"][0]
    if case=="unknown":
        target["unit"]="v"
    elif case=="double":
        data["2"].append(row())
    elif case=="role":
        target["evidence"][0]["role"]="qualifies"
    elif case=="version":
        target["version"]="two"
    elif case=="approved":
        target["state"]="approved"
    else:
        target["evidence"]=[]
    with pytest.raises(ValueError):
        audit.report(data,{"u":set()})

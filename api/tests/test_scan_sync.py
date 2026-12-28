from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def mod(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))
    from books import scan_sync
    return scan_sync


def trio(mod, *, missing=False):
    def page(pid,checked=False):
        return dict(page=pid,revision="r",visual_review=None,academic_acceptance=None,
                    witness="old" if checked else None,
                    blocks={"b":dict(uses=[["draft","author","quote","sentence"]],
                                     observation="same" if checked else "unchecked")})
    work = dict(pages=[page("old",True),page("new"),page("stamp")],model_calls=0,
                source="head",knowledge="graph",layout="l",positions="pos",previous="prev",
                checks="checks",version="v",code=[],new_sentences=2,priority={},
                academic_acceptance=None,visual_review=None,published=False)
    plan = dict(worklist=mod.key(work),targets={"new":dict(tag="tag",reason="equal"),
                "stamp":dict(tag=None,reason="unsupported_frame")})
    report = dict(batch=None,academic_acceptance=None,visual_review=None,published=False,
                  counts=dict(pages=2,needed=int(missing),available=int(not missing)),
                  pointers={} if missing else {"new":["tag","digest"]},
                  cited={} if missing else {"same":1},plan=mod.key(plan))
    return work,report,plan


def test_complete_unbatched_only_with_manual_exception(mod):
    work,report,plan = trio(mod)
    assert mod.decide(work,report,plan)==dict(missing=0,manual=1,available=1,link=True)
    assert mod.decide(*trio(mod,missing=True))==dict(missing=1,manual=1,available=0,link=False)


def test_cached_prefix_is_not_automatically_promoted(mod):
    work,report,plan = trio(mod)
    work["pages"].append(dict(deepcopy(work["pages"][1]),page="other"))
    plan["targets"]["other"]=dict(tag="second",reason="equal")
    report["counts"].update(pages=3,needed=1)
    plan["worklist"]=mod.key(work)
    report["plan"]=mod.key(plan)
    assert mod.decide(work,report,plan)==dict(missing=1,manual=1,available=1,link=False)


def test_after_link_only_manual_pages_do_not_need_recognition(mod):
    work,report,plan = trio(mod)
    work["pages"].pop(1)
    work["supplement"]="previous"
    plan["targets"].pop("new")
    plan["worklist"]=mod.key(work)
    report.update(pointers={},cited={},plan=mod.key(plan),counts={"pages":1})
    assert mod.decide(work,report,plan)==dict(missing=0,manual=1,available=0,link=False)


@pytest.mark.parametrize("field",["source","plan","batch","calls","count","claim","publication",
                                  "manual","tag","pointer","mixed","already","approved"])
def test_foreign_incomplete_or_approved(mod,field):
    work,report,plan = trio(mod)
    if field=="source":
        work["source"]="older"
    if field=="plan":
        report["plan"]="other"
    if field=="batch":
        report["batch"]=4
    if field=="calls":
        report["counts"]["calls"]=1
    if field=="count":
        report["counts"]["available"]=0
    if field=="claim":
        report["academic_acceptance"]=False
    if field=="publication":
        report["published"]=True
    if field=="manual":
        plan["targets"]["stamp"]["reason"]="unexpected"
        report["plan"]=mod.key(plan)
    if field=="tag":
        report["pointers"]["new"][0]="other"
    if field=="pointer":
        report["pointers"]["stamp"]=["tag","digest"]
    if field=="mixed":
        plan["targets"].pop("stamp")
        report["plan"]=mod.key(plan)
    if field in ("already","approved"):
        work.update({"supplement":"linked"} if field=="already" else {"visual_review":True})
        plan["worklist"]=mod.key(work)
        report["plan"]=mod.key(plan)
    with pytest.raises(ValueError):
        mod.decide(work,report,plan)


@pytest.mark.parametrize("field",["source","lost_page","stamp","earlier","role","scope","missing",
                                  "cited","witness","approval","reorder","intact"])
def test_preserves_original_and_scope(mod,field):
    work,report,plan = trio(mod)
    changed = deepcopy(work)
    changed["supplement"]=mod.key(report)
    old,new,manual = changed["pages"]
    new["witness"]="verified"
    block = new["blocks"]["b"]
    block["observation"]="same"
    if field=="source":
        changed["source"]="new"
    if field=="lost_page":
        changed["pages"].pop()
    if field=="stamp":
        manual["witness"]="forced"
    if field=="earlier":
        old["witness"]="substituted"
    if field=="role":
        block["uses"][0][1]="critic"
    if field=="scope":
        new["revision"]="newer"
    if field=="missing":
        block["observation"]="unchecked"
    if field=="cited":
        block["observation"]="different"
    if field=="witness":
        new["witness"]=None
    if field=="approval":
        changed["academic_acceptance"]=True
    if field=="reorder":
        changed["pages"].reverse()
    if field in ("reorder","intact"):
        mod.verify_update(work,changed,report)
    else:
        with pytest.raises(ValueError):
            mod.verify_update(work,changed,report)


@pytest.mark.parametrize("fault",["normal","linked","branch","calls","approved","batch","stale","moved",
                                   "mixed","manual","unexpected","partial","switched","mismatched"])
def test_preview_requires_verified_unlinked_inventory(mod,fault):
    import scan_preview as preview
    work,report,plan=trio(mod)
    work["counts"]={"pages":4}
    work["pages"].append(dict(deepcopy(work["pages"][1]),page="later"))
    report["counts"].update(needed=1,pages=3)
    plan["targets"]["later"]=dict(tag="later",reason="equal")
    plan.update(version="remaining-scans-1",worklist=mod.key(work))
    report["plan"]=mod.key(plan)
    sync=dict(version="scan-sync-1",base=mod.key(work),final=mod.key(work),source=work["source"],
              recognitions=0,model_calls=0,published=False,visual_review=None,academic_acceptance=None,
              action=mod.decide(work,report,plan),receipt="receipt",inventory=mod.key(plan),counts=work["counts"])
    entry={"worklist":mod.key(work),"checkpoint":"sync"}
    fetch={"sync":sync,"receipt":report,mod.key(plan):plan}.__getitem__
    if fault=="normal":
        assert preview.inventory(work,entry,fetch)[1]==report["pointers"]
        return
    if fault=="linked": sync["final"]="new"
    if fault=="branch": sync["source"]="third"
    if fault=="calls": sync["recognitions"]=1
    if fault=="approved": report["visual_review"]=True
    if fault=="batch": report["batch"]=1
    if fault=="stale": work["source"]="moved"
    if fault=="moved": entry["worklist"]="old"
    if fault=="mixed": report["pointers"]["new"][0]="changed"
    if fault=="manual": report["pointers"]["stamp"]=["forced","abc"]
    if fault=="unexpected": plan["targets"]["stamp"]["reason"]="edit"
    if fault=="partial": report["counts"]["needed"]=0
    if fault=="switched": sync["action"]["link"]=True
    if fault=="mismatched": report["plan"]="changed"
    with pytest.raises(ValueError):
        preview.inventory(work,entry,fetch)


@pytest.mark.parametrize("fault",["normal","different_page","old_layout","bad_label","changed_text","draft",
                                   "accepted","lost_block","incomplete","duplicate","program","already_seen"])
def test_provisional_alignment_keeps_pdf_block_ordinals(mod,fault):
    from types import SimpleNamespace
    import scan_preview as preview
    snap=SimpleNamespace(blocks=[{"id":"first"},{"id":"gap"},{"id":"last"}],geometry={"box":"whole"},
        content_hash="text",pk="page",document_revision_id="rev",page_number=9)
    row=dict(snapshot="snapshot",page="page",revision="rev",number=9,checksum="text",witness=None,
             layout=mod.key([snap.blocks,snap.geometry]),blocks={
              "first":dict(uses=[],observation="unchecked"),"last":dict(uses=[["draft"]],observation="unchecked")})
    plan=dict(program="recognizer",targets={"page":{"tag":"page_key"}})
    image=dict(visual_review=None,approved=False,snapshot="snapshot",content="text",page="page",
               layout=row["layout"],states=dict(first="same",gap="different",last="not_aligned"))
    def fetch(tag,stamp):
        assert tag=="page_key" and stamp=="pin"
        return dict(program="recognizer",result=image)
    if fault=="normal":
        hint=preview.marks(row,plan,("page_key","pin"),snap,fetch)
        assert "未对齐 · 有引据 · 第3块" in hint and "仅作语境 · 第1块" in hint and "第2块" not in hint
        assert all(x["observation"]=="unchecked" for x in row["blocks"].values())
        return
    if fault=="different_page": snap.page_number=8
    if fault=="old_layout": snap.geometry={}
    if fault=="bad_label": image["states"]["last"]="unsafe"
    if fault=="changed_text": snap.content_hash="edited"
    if fault=="draft": row["witness"]="old"
    if fault=="accepted": image["approved"]=True
    if fault=="lost_block": row["blocks"]["missing"]={}
    if fault=="incomplete": image["states"].pop("gap")
    if fault=="duplicate": snap.blocks.append(snap.blocks[-1])
    if fault=="program": plan["program"]="another"
    if fault=="already_seen": row["blocks"]["first"]["observation"]="same"
    with pytest.raises(ValueError):
        preview.marks(row,plan,("page_key","pin"),snap,fetch)


def test_empty_recognition_requires_separate_attempt_and_matching_summary(mod):
    work,report,plan = trio(mod)
    target = plan["targets"]["stamp"]
    target.update(reason="empty_recognition")
    report["plan"] = mod.key(plan)
    with pytest.raises(ValueError,match="missing_empty_attempt"):
        mod.decide(work,report,plan)
    report["counts"]["empty_recognition"] = 1
    with pytest.raises(ValueError,match="missing_empty_attempt"):
        mod.decide(work,report,plan)
    target.update(attempt="a"*64,receipt="b"*64)
    report["plan"] = mod.key(plan)
    assert mod.decide(work,report,plan)==dict(missing=0,manual=1,available=1,link=True)
    report["pointers"]["stamp"]=["a"*64,"b"*64]
    with pytest.raises(ValueError):
        mod.decide(work,report,plan)


@pytest.mark.parametrize("fault",[None,"page","changed_source","published","batch","missing","other"])
def test_final_worklist_keeps_manual_reasons_only_for_current_pages(mod,fault):
    import scan_preview as display
    original,report,plan = trio(mod)
    final=deepcopy(original)
    final["supplement"]="supplement"
    final["pages"][1]["witness"]="seen"
    data={"supplement":report,report["plan"]:plan,plan["worklist"]:original}
    if fault=="page":
        final["pages"][-1]["revision"]="replaced"
    if fault=="changed_source":
        final["source"]="replacement"
    if fault=="published":
        report["published"]=True
    if fault=="batch":
        report["batch"]=2
    if fault=="missing":
        report["counts"]["needed"]=1
    if fault=="other":
        plan["targets"]["stamp"]["reason"]="offline"
    if fault is not None:
        with pytest.raises(ValueError,match="different_manual_list"):
            display.linked_exceptions(final,data.__getitem__)
    else:
        _,ready,pending=display.linked_exceptions(final,data.__getitem__)
        assert not ready and pending=={"stamp":final["pages"][-1]}

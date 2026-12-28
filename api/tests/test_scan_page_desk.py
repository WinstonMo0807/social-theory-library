from pathlib import Path
from types import SimpleNamespace

import pytest

from catalog.services.academic_reading import digest
from .test_academic_reading import volume

REV = "00000000-0000-4000-8000-000000000001"
ASSET = "00000000-0000-4000-8000-000000000002"


@pytest.fixture
def ui(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import scan_page_desk
    return scan_page_desk


@pytest.fixture
def sample():
    book = volume("甲方\n甲方","条件",rev=REV)
    book.source["asset"]=ASSET
    parent = book.evidence([(1,0,5)])
    cited = book.evidence([(1,3,5)])
    end = book.evidence([(2,0,2)])
    snap = SimpleNamespace(pk="1",document_revision_id=REV,text_source="ocr",page_number=1,
                           text="甲方\n甲方",content_hash=book.pages[0].checksum,geometry={},
                           blocks=[dict(id="a",text="甲方"),dict(id="b",text="甲方")])
    groups = {}
    bindings = []
    for uid,role in (("u","supports"),("v","opposes")):
        bindings.append([uid,role,cited["id"],parent["id"]])
        groups[uid] = dict(unit=dict(question="问题",statement="解释",scope=""),
            selected=[dict(ref=cited,parent=parent,role=role),dict(ref=end,parent=end,role="qualifies")])
    view = SimpleNamespace(book=book,entries=groups)
    row = dict(number=1,page="1",revision=REV,snapshot=book.snapshot,checksum=snap.content_hash,
               layout=digest([snap.blocks,snap.geometry]),visual_review=None,academic_acceptance=None,
               uses=2,drafts=2,witness="seen",blocks={
               "a":dict(parents={parent["id"]:0},observation="same",uses=[]),
               "b":dict(parents={parent["id"]:0},observation="different",uses=bindings)})
    return view,row,snap,{parent["id"]:parent}


def card(ui,sample,q=""):
    return ui.page_card(*sample,q,"工作稿",lambda:None)


def test_page_role_is_attached_to_second_occurrence_and_keeps_conditions(ui,sample):
    report = card(ui,sample)
    assert len(report["origins"])==2
    for o in report["origins"]:
        assert o["scope"]=="未写明" and len(o["paths"])==2
        cited,condition = o["paths"]
        assert "本页第2块" in cited["label"] and "同稿另引" in condition["label"]
        lookup = {r["key"]:r for r in report["proofs"]}
        assert lookup[cited["proofKeys"][0]]["start"]==3
        assert lookup[condition["proofKeys"][0]]["page"]==2
        assert all(REV in r["url"] and ASSET in r["url"] for r in report["proofs"])
    assert ui.flags(sample[1])=={"文字差异","多稿共用","用途不同","同段异用"}
    assert all(card(ui,sample,term)==report for term in ("甲方","问题","解释","1"))
    assert card(ui,sample,"2") is None and card(ui,sample,"不存在") is None


def test_no_invented_draft_when_only_context_is_available(ui,sample):
    view,row,snap,_ = sample
    view.entries.clear()
    row["uses"]=row["drafts"]=0
    row["blocks"]["b"]["uses"].clear()
    assert "仅作语境" in ui.flags(row)
    report = card(ui,sample)
    assert not report["origins"] and len(report["proofs"])==1 and "未被" in report["text"]


@pytest.mark.parametrize("field",["revision","page","snapshot","layout","visual_review","academic_acceptance"])
def test_no_cross_version_or_inherited_conclusion(ui,sample,field):
    sample[1][field]="other"
    with pytest.raises(ValueError,match="changed_page"):
        card(ui,sample)


@pytest.mark.parametrize("fault",["role","moved","witness","missing_draft","altered_text","wrong_parent"])
def test_one_changed_block_or_use_stops_whole_request(ui,sample,fault):
    view,row,snap,_ = sample
    a,b = row["blocks"].values()
    if fault=="role":
        b["uses"][0][1]="opposes"
    elif fault=="moved":
        a["uses"],b["uses"]=b["uses"],[]
    elif fault=="witness":
        row["witness"]=None
    elif fault=="missing_draft":
        view.entries.pop("u")
    elif fault=="altered_text":
        snap.text="改动"
    else:
        b["parents"].clear()
    with pytest.raises(ValueError):
        card(ui,sample)


def test_current_or_missing_report_only(ui,monkeypatch):
    source = dict(checkpoint="read")
    states = [dict(checkpoint=k,source="read") for k in ("knowledge","layout","checks","report")]
    states[1].update(state="private_layout_trial",knowledge="knowledge")
    states[2].update(state="image_comparison")
    states[3].update(state="private_page_review",version=ui.scan_worklist.VERSION)
    code = ui.sha256(Path(ui.scan_worklist.__file__).read_bytes()).hexdigest()
    obj = dict(version=ui.scan_worklist.VERSION,source="read",code=["",code],published=False,
               visual_review=None,academic_acceptance=None,knowledge="knowledge",layout="layout",
               checks="checks",counts=dict(pages=0),pages=[])
    monkeypatch.setattr(ui,"artifact",lambda name:obj)
    assert ui.current_worklist(source,states)==obj
    assert ui.current_worklist(source,[*states[:3],{}]) is None
    for i in range(3):
        changed=states.copy()
        changed[i]=dict(states[i],checkpoint="next")
        assert ui.current_worklist(source,changed) is None
    obj["published"]=True
    with pytest.raises(ValueError):
        ui.current_worklist(source,states)


def test_numeric_filter_and_unknown_tag(ui):
    assert ui.parse("  #多稿共用  38  ")==("多稿共用","38")
    assert ui.parse("问题 用法")==("","问题 用法")
    with pytest.raises(ValueError,match="unknown_filter"):
        ui.parse("#不存在 38")

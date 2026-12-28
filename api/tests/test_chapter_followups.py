from types import SimpleNamespace
import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import chapter_followups as cf, reading_interruptions as gaps
from .test_academic_reading import guard
from .test_book_compilation import prepare
from .test_chapter_qualifiers import fixture, contents


def example(bridge="家庭劳作依旧常见。",last="但是仍须另查。"):
    args = fixture("家庭劳作发生改变。另看邻县。这里另有一例。"+bridge+last,[dict(依据=["1"],限定=[])])
    entries = contents(args)
    return args[0],cf.cq.build(*args,visible=entries),entries


def test_antecedent_and_following_clause_are_recoverable_but_not_evidence():
    book,dossier,entries = example()
    result = cf.build(book,dossier,guard)
    link, = result.links()
    assert (link["source_index"],link["bridge_index"],link["target_index"])==(1,4,5)
    assert not dossier.links() and link["category"]=="contrast"
    assert not link["publication_eligible"] and not link["retrieval_eligible"]
    assert not link["speaker_verified"] and link["meaning"]=="unverified"
    assert all(book.verify(result.proofs[i])==["家庭劳作"] for i in link["match"])
    assert link["id"] in result.graph.affected([link["focus"]])
    view = SimpleNamespace(book=book,entries=entries)
    card, = cf.cards(view,result,"家庭劳作",guard)
    assert all(book.verify(ref) for ref,_ in card["evidence"])
    assert "尚未完成二读" in card["text"] and "向后3句" in card["text"]
    assert not list(cf.cards(view,result,"与本案无关的字样",guard))
    for off in [link["focus"],link["proposal"],link["basis"],*link["match"],link["id"],book.snapshot]:
        changed = cf.build(book,dossier,guard,withdrawn={off})
        assert changed is None or not changed.links()
    assert cf.build(book,dossier,guard).links()==[link]


@pytest.mark.parametrize("case",["new_section","different_heading","gap","quoted","anomaly","disputed"])
def test_no_crossing_unsupported_boundaries(case):
    book,dossier,_ = example()
    previous,last = dossier.thread.rows[-2:]
    options = {}
    if case=="new_section":
        last["run"]+=1
    elif case=="different_heading":
        last["heading"]="changed"
    elif case=="gap":
        last["ordinal"]+=1
    elif case=="quoted":
        previous["flags"]=["quoted_before"]
    elif case=="anomaly":
        last["second"]="原文异常"
    else:
        options["disputed"]={previous["original"]}
    assert not cf.build(book,dossier,guard,**options).links()


@pytest.mark.parametrize("bridge,last",[
    ("这里提及空心社会。","但是仍须另查。"),
    ("家庭劳作依旧常见。","这里没有任何提示。"),
    ("家庭劳作依旧常见。","家庭劳作只适用于该区。"),
])
def test_skip_generated_words_no_marker_and_already_suggested(bridge,last):
    book,dossier,_ = example(bridge,last)
    assert not cf.build(book,dossier,guard).links()


def test_gap_inventory_refuses_stale_or_double_counted_lines():
    audit = dict(source="s",knowledge="k",layout="l",publication=False,academic_acceptance=None,
                 counts=dict(after_failure=1,blocked_single=1),interruptions=[[3,0,"doc",4,5,"manual"]])
    assert list(gaps.inventory(audit,"s","k","l"))==[3]
    for k in ("source","knowledge","layout","publication","academic_acceptance"):
        with pytest.raises(ValueError):
            gaps.inventory(dict(audit,**{k:True}),"s","k","l")
    with pytest.raises(ValueError,match="duplicate_gap"):
        gaps.inventory(dict(audit,interruptions=audit["interruptions"]*2),"s","k","l")


def test_manual_gap_when_no_other_draft_and_no_extrapolation(monkeypatch):
    (book,plan,atlas,queue,history),raw,_ = prepare()
    # The fixture freezes 32-character windows rather than the real shelf's 780.
    monkeypatch.setattr(type(book),"plan",lambda self,check,width:plan)
    first = queue["runs"][0]["packets"][0]["input"]
    ledger = gaps.bc.rp.project(queue,atlas,history,{first:digest(raw[first])})
    store = {digest(x):x for x in [queue,atlas,history,ledger]}
    store.update(raw)
    part = dict(edition=book.source["edition"],entry=gaps.bc.edition_entry(book,ledger,[]),
                queue=digest(queue),legacy=digest(history),
                summary=gaps.bc.summarize(atlas,queue,ledger,[]))
    def show(h=first,i=1):
        return list(gaps.cards(book,part,[(0,h,i,i+1,"manual")],lambda k,*args:store[k],"人工核读",guard))
    card, = show()
    assert len(card["evidence"])==3 and card["evidence"][1][1]=="待核原句"
    assert all(book.verify(ref) for ref,_ in card["evidence"])
    with pytest.raises(ValueError,match="missing_inputs"):
        show("unknown")
    with pytest.raises(ValueError,match="no_longer_missing"):
        show(i=3)

from types import SimpleNamespace

import pytest

from catalog.services.academic_links import MentionIndex
from catalog.services.academic_reading import digest
from catalog.services.research import chapter_qualifiers as cq
from .test_academic_reading import guard
from .test_chapter_lookups import prepare
from .test_chapter_threads import setup_chapter, oc
from .test_continuous_reading import answer
from .test_ordered_compilation import setup
from .test_reading_context import scenario


def contents(args):
    return {e["unit"]["id"]:e for rec in args[6] for e in rec["entries"]}


def test_exact_echo_across_section_reopens_both_proofs_and_groups_two_readings():
    args = setup_chapter()
    book = args[0]
    entries = contents(args)
    dossier = cq.build(*args, visible=entries)
    edges = dossier.links()
    assert len(edges) == 2 and {e["proposal"] for e in edges} == entries.keys()
    for e in edges:
        assert e["visibility"] == "outside" and not e["roles"] and e["method"] == "echo"
        assert e["category"] == "condition" and e["source_index"] == 2 and e["target_index"] == 4
        assert all("".join(book.verify(dossier.proofs[t])) == "家庭劳作" for t in e["match"])
        assert not e["speaker_verified"] and not e["publication_eligible"] and not e["retrieval_eligible"]
        assert e["meaning"] == "unverified"
    review = SimpleNamespace(book=book, entries=entries)
    card, = cq.cards(review,dossier,"家庭劳作",guard)
    assert "2 份释义" in card["kind"] and "待查句尚未二读" in card["text"]
    assert not list(cq.cards(review,dossier,"另一章独有",guard))
    assert all(book.verify(p) for p,_ in card["evidence"])
    assert not dossier.graph.collection(kind="relation") or not {
        e["id"] for e in edges} & {e["id"] for e in dossier.graph.collection(kind="relation")}


@pytest.mark.parametrize("field", ["basis","focus","proposal","input","id","other","page","lexicon","record"])
def test_withdrawal_never_reappears_as_an_unattributed_claim(field):
    args = setup_chapter()
    visible = contents(args)
    before = cq.build(*args, visible=visible)
    edge = before.links()[0]
    target = dict(other=edge["match"][1], page="3", lexicon=args[8].fingerprint, record=args[6][0]["id"])
    blocked = {target.get(field) or edge.get(field)}
    result = cq.build(*args, visible=visible, withdrawn=blocked)
    assert not result or edge["id"] not in {row["id"] for row in result.links()}
    assert cq.build(*args, visible=visible).links() == before.links()
    hidden = cq.build(*args, visible=visible.keys()-{edge["proposal"]})
    assert len(hidden.links()) == 1 and hidden.links()[0]["proposal"] != edge["proposal"]


def fixture(text, selections):
    h = [dict(id="chapter",page=1,start=0,order=1,length=3,kind="chapter")]
    data = prepare(["第一章。"+text],h)
    book,plan,atlas,queue = data
    rows = cq.ct.rq.reopen(*data,0,"m",guard)
    req = oc.cr.request(book,rows,0,len(rows),"m")
    initial = answer(req,{str(i+1):"论点" for i in range(len(rows))})
    stamp = digest(initial)
    ledger = dict(queue=digest(queue),runs=[dict(counts=dict(complete_runs=1))],replies={req[0]:stamp})
    packet = oc.Packet(0,0,0,len(rows),req[0],stamp,tuple(map(tuple,oc.cr.bind(
        book,rows,0,len(rows),"m",initial))))
    req = oc.request(book,rows,1,2,"m")
    items = [dict(setup()[3],问题=f"议题{i}",释义="额外术语空心社会",举例=[],**spec)
             for i,spec in enumerate(selections)]
    record = oc.bind(book,rows,packet,1,2,"m",answer(req,dict(判断=items,待查="")))
    return [book,plan,atlas,queue,ledger,0,[record],lambda *_:initial,MentionIndex({"entries":[]}),guard]


def test_same_clause_means_different_things_to_different_readings():
    args = fixture("只有档案齐全，才能比较收入。", [dict(依据=["2"],限定=[]),dict(依据=["2"],限定=["1"])])
    entries = contents(args)
    out = cq.build(*args,visible=entries)
    assert {v["visibility"] for v in out.links()} == {"selectable","chosen"}
    chosen, = [v for v in out.links() if v["visibility"]=="chosen"]
    assert chosen["roles"] == ["qualifies","supports"]
    card, = cq.cards(SimpleNamespace(book=args[0],entries=entries),out,"",guard)
    assert "1 份释义" in card["kind"]


@pytest.mark.parametrize("text,expected", [
    ("工资上涨。但是仍有例外。", "turn"),
    ("工资上涨。讨论无关。空心社会仅限于一例。", None),
    ("工资上涨。仅限于其他地域。", None),
    ("工资上涨。一个例子。工资上涨只适用于该区。", "echo"),
])
def test_no_inference_from_adjacency_alone_or_generated_words(text,expected):
    args = fixture(text,[dict(依据=["1"],限定=[])])
    out = cq.build(*args,visible=contents(args))
    assert {r["method"] for r in out.links()} == ({expected} if expected else set())
    if expected:
        assert all(not r["roles"] and r["visibility"] == ("background" if expected=="turn" else "outside")
                   for r in out.links())


@pytest.mark.parametrize("retry",[True,False])
def test_half_of_cross_page_cue_is_not_full_input(retry):
    book,rows,record = scenario(retry)
    body = cq.context._input(book,rows,record)
    piece = rows[3].proof
    data = dict(original=piece["id"],run=0,ordinal=3,focus=cq.ct.look.narrow(book,piece,99,101))
    assert cq.exposure(book,data,record["entries"][0],record,body,0,piece) == ("partial",[])
    assert cq.exposure(book,data,record["entries"][0],record,body,1,piece) == ("outside",[])

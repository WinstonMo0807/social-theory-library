from copy import deepcopy

import pytest

from catalog.services.retrieval import argument_transitions as at, argument_evidence as ev
from catalog.services.retrieval import transition_locations as nav
from .test_academic_reading import volume, guard, digest
from .test_continuous_reading import family, answer


def pair():
    book = volume("先说明背景。小组的决策方式不同。例", "如，甲组逐一表决。另有例外。")
    _, run, rows = next(family(book))
    a = ev.side(book, rows[1], [rows[0]], limit=3)
    b = ev.side(book, rows[2], after=[rows[3]], limit=2)
    raw = answer(ev.request(book,a,b,"m"),dict(甲据="1",乙据="2",甲说话人="",乙说话人="甲组",
                    作用="乙举例说明甲",缺口="无",理由="乙给出甲所述做法之一。"))
    return book, a, b, raw


def test_direction_and_dependencies_include_clipped_context():
    book, a, b, raw = pair()
    r = ev.bind(book,a,b,"m",raw)
    first,second,edge = r["nodes"]
    assert edge["subject"]==second["id"] and edge["target"]==first["id"]
    assert edge["predicate"]=="illustrates" and second["voice"]=="未明"
    assert book.verify(r["suggested_voices"]["乙"])==["甲组"]
    assert not r["publication_eligible"] and not r["retrieval_eligible"]
    sample = [(a,b,"m",raw)]
    notes = ev.notebook(book,sample)
    assert len(notes.notes)==3 and not notes.graph.collection(kind="reading_lead")
    for ref in [*a["context"], *b["context"], *r["clauses"].values(), *r["suggested_voices"].values()]:
        assert not ev.notebook(book,sample,[ref["id"]]).notes
    assert notes.dependency_map()==ev.notebook(book,sample).dependency_map()


@pytest.mark.parametrize("k,v", [("甲据","无"),("乙说话人","未明"),("缺口","所指不清"),
                                  ("作用","证据不足"),("理由"," ")])
def test_abstention_or_unsupported_voice_holds_edge(k,v):
    book,a,b,raw = pair()
    raw["reply"][k] = v
    r = ev.bind(book,a,b,"m",raw)
    assert r["status"]=="held" and r["review"] and not r["nodes"]


def test_no_swapped_evidence_or_inferred_influence():
    book,a,b,raw = pair()
    for args in [(b,a,"m"),(a,b,"other"),(a,a,"m")]:
        with pytest.raises(ValueError):
            ev.bind(book,*args,raw)
    forged = deepcopy(a)
    forged["body"]["前文"] = "添加的内容"
    with pytest.raises(ValueError,match="wrong_context"):
        ev.bind(book,forged,b,"m",raw)
    raw["reply"]["作用"]="甲影响乙"
    with pytest.raises(ValueError,match="schema"):
        ev.bind(book,a,b,"m",raw)


def test_cues_survive_same_window_and_respect_boundaries():
    book = volume("社会结构不同。因而，社会结构不同。"," ", "因此不作判断。")
    _,_,rows = next(family(book))
    only, = at.pairs(rows,book,guard)
    assert only["shared_window"] and only["kind"]=="result"
    assert at.features(book,*rows[:2])["one_phrase"]
    assert at.marker("  For example,")== "example" and at.marker("Howeverly") is None
    assert at.marker("與此相反")== "contrast" and at.marker("这是因为")== "reason"
    assert at.marker("不能由此可见。") is None


def test_headings_repartition_and_cancellation():
    book = volume("原有结论。","不过，另有材料。"+"条件不同。"*6+"因此需要限定。",
                  headings=[dict(page=1,start=0,order=0,id="h"),dict(page=2,start=0,order=1,id="b")])
    def nominated(width):
        return [(p["kind"],p["id"]) for _,_,rows in family(book,width)
                for p in at.pairs(rows,book,guard)]
    assert nominated(32)==nominated(80)
    assert [k for k,_ in nominated(32)]==["result"]
    rows = list(family(book))[1][2]
    def stop():
        raise InterruptedError
    with pytest.raises(InterruptedError):
        list(at.pairs(rows,book,stop))


def test_rehashed_nonadjacent_ranges_are_not_a_citation():
    book = volume("方法不同。材料不足。因此需要核实。")
    _,run,rows = next(family(book))
    atlas = dict(snapshot=book.snapshot,edition="e",runs=[run])
    ends = [rows[0],rows[2]]
    uid = digest([at.VERSION,book.snapshot,*[r.proof["id"] for r in ends]])
    record = [uid,0,2,"result",[nav.compact(r) for r in ends],[],[]]
    with pytest.raises(ValueError,match="nonadjacent"):
        nav.bind(book,atlas,record)


def test_index_binds_both_sentences_and_filters_each_separately():
    book, a, b, _ = pair()
    _,run,rows = next(family(book))
    atlas = dict(snapshot=book.snapshot,edition="e",runs=[run])
    cue, = at.pairs(rows,book,guard)
    record = [cue["id"],0,2,cue["kind"],[nav.compact(x) for x in rows[1:3]],[],[]]
    table = dict(snapshot=book.snapshot,version=nav.VERSION,atlas=digest(atlas),records=[record])
    def scan(needle="",kind="all",selected=()):
        return list(nav.matches(book,atlas,table,needle,kind,guard,selected))
    assert scan("例如","example")==[(record,a["row"].proof,b["row"].proof)]
    assert not scan("不同。例如") and not scan("","reason") and not scan("","review")
    assert scan("","review",[cue["id"]])==scan()
    with pytest.raises(ValueError):
        scan("","review",["absent"])
    with pytest.raises(ValueError):
        scan("","displaced")
    with pytest.raises(ValueError):
        nav.validate(book,atlas,dict(table,version="old"))
    with pytest.raises(ValueError):
        nav.bind(book,dict(atlas,runs=[dict(run,start=[2,0])]),record)
    record[4][1][0][2] -= 1
    with pytest.raises(ValueError):
        scan()

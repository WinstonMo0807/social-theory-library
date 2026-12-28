from copy import deepcopy

import pytest

from catalog.services.research import adjacent_arguments as aa, reading_register as rr, book_review
from .test_ordered_compilation import setup, oc, guard, digest, answer


def example(*, missing=False, no_text=False, only_hold=False):
    book, rows, packet, item = setup()
    first = dict(item,释义="部分村落没有档案",举例=[],问题="旧稿的问题")
    held = dict(first,依据=[],释义="线索不明" if no_text else first["释义"])
    data = [([held] if only_hold else [first,held]),[]]
    records, raw, index = [],{},[]
    for k,items in enumerate(data):
        req = oc.request(book,rows,k,k+1,"m")
        raw[req[0]] = answer(req,dict(判断=items,待查=""))
        ref = rows[k].proof
        tags, uses = ["仅初读"], []
        if not (k and missing):
            record = oc.bind(book,rows,packet,k,k+1,"m",raw[req[0]])
            records.append(record)
            tags = ["已二读"]
            uses = [[uid,role,"作者",pid] for uid,role,pid in record["coverage"][0]["uses"]]
        index.append([0,k,rows[k].stream,ref["id"],rr.ranges(ref),"论点",tags,uses])
    part = dict(edition=book.source["edition"],entry=dict(snapshot=book.snapshot,bindings=[[r["id"]] for r in records]),
                summary=dict(groups=[dict(id="chapter",runs=[0])],counts=dict(first=2,second=len(records))))
    table = dict(edition=part["edition"],snapshot=book.snapshot,rows=index,state=rr.VERSION,
                 part=digest(part),publication=False,academic_acceptance=None)
    ids = {e["unit"]["id"] for r in records for e in r["entries"]}

    def build(blocked=(), off=(), hide=()):
        view = book_review.EditionReview(book,records,ids-set(hide),guard)
        return aa.plan(view,part,table,records,blocked,lambda k,s:raw[k],guard,withdrawn=off)
    return book,records,raw,table,build


def pair(book,w):
    answers = []
    for v in range(2):
        req = aa.ca.request(book,w,"m",v)
        assert set(req[2])=={"原文","中心句"} and req[2]["中心句"]==req[2]["原文"][1][0]
        assert "旧稿的问题" not in str(req) and req[2]["原文"][1][1]=="部分村落没有档案。"
        ids = aa.ca.labels(w,v)
        link = dict(句=ids[0],作用="限定",原意="需要档案齐备",发言="未明",理由="有条件")
        answers.append(answer(req,dict(问题="能否比较",释义="村落间有差异",发言="未明",
                                       范围="",联系=[link] if not v else [],待查="适用条件待核")))
    return answers


def test_one_source_pair_can_revisit_distinct_proposals_without_rewriting_either():
    book,records,raw,table,build = example()
    original = deepcopy(records)
    jobs, held = build()
    job, = jobs.values()
    w,questions,deps = job
    assert not held and len(questions)==2 and {q[1] for q in questions}=={"missing_basis","draft"}
    assert not w.drafts and len(w.refs[1]["segments"])==2
    answers = pair(book,w)
    result = aa.bind(book,job,"m",answers)
    assert result["academic_acceptance"] is None and not result["retrieval"] and not result["publication"]
    link, = result["source"]["links"]
    assert link["other"] and link["index"]==0 and link["predicate"]=="qualifies" and len(link["links"])==1
    assert records==original and "旧稿的问题" not in str(result)
    with pytest.raises(ValueError):
        aa.bind(book,job,"m",answers[:1])
    with pytest.raises(ValueError):
        aa.bind(book,job,"m",answers[::-1])
    for key in [records[0]["id"],records[1]["source"]["response"],w.refs[1]["id"],
                w.group,questions[0][0],digest(answers[0]),answers[1]["input"],link["links"][0],digest(result)]:
        with pytest.raises(ValueError):
            aa.bind(book,job,"m",answers,withdrawn=[key])
    hidden = records[0]["entries"][0]["unit"]["id"]
    retained, = build(hide={hidden})[0].values()
    assert len(retained[1])==1 and retained[1][0][1]=="missing_basis"


@pytest.mark.parametrize("tag",["标题","目录","异常","未归章","题文","gap","dispute"])
def test_rejects_a_boundary_even_if_the_phrase_is_an_exact_match(tag):
    _,records,_,table,build = example(only_hold=True)
    blocked = []
    if tag=="gap":
        table["rows"][1][2] += 1
    elif tag=="dispute":
        blocked = [table["rows"][1][3]]
    else:
        table["rows"][1][6].append(tag)
    jobs, held = build(blocked)
    assert not jobs and len(held)==1 and held[0][1]==("disputed" if blocked else "boundary")


def test_preserve_unanswered_claim_and_refuse_moved_data():
    _,_,_,_,missing = example(missing=True,only_hold=True)
    assert missing()[1][0][1]=="await_second_read"
    _,records,raw,_,build = example(no_text=True,only_hold=True)
    assert build()[1][0][1]=="no_context_only_match"
    with pytest.raises(ValueError):
        build(off={records[1]["source"]["input"]})
    raw[records[0]["source"]["input"]]["reply"]["判断"][0]["释义"] = "改变"
    with pytest.raises(ValueError,match="changed_answer"):
        build()


def test_one_answer_does_not_complete_pair_and_cached_receipts_survive_pause(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    root = Path(__file__).resolve().parents[2]
    for place in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/place))
    from maintenance import adjacent_arguments as driver
    book,_,_,_,build = example()
    job, = build()[0].values()
    one,two = pair(book,job[0])
    monkeypatch.setattr(driver.trial,"MODEL","m")
    reader = SimpleNamespace(check=guard,maximum=0,calls=0)
    store = {one["input"]:one}
    inputs = [one["input"],two["input"]]

    def resume():
        return driver.read_pair(book,job,inputs,reader,store,guard,False,())

    first = resume()
    assert first["state"]=="pending" and len(first["usage"])==1 and "result" not in first
    stop = driver.key(["argument-incomplete",two["input"]])
    store[stop] = dict(input=two["input"],status="incomplete")
    assert resume()["state"]=="incomplete"
    del store[stop]
    store[two["input"]] = two
    done = resume()
    assert done["state"]=="compared" and len(done["usage"])==2 and done==resume()
    assert not reader.calls and done["result"]["academic_acceptance"] is None
    store[one["input"]] = two
    with pytest.raises(ValueError):
        resume()


def test_changing_only_the_user_claim_cannot_authorize_a_different_trial():
    book,_,_,_,build = example()
    job, = build()[0].values()
    window,questions,deps = job
    fake = [[digest("another"),"missing_basis","before"]]
    with pytest.raises(ValueError,match="inactive_pair"):
        aa.bind(book,(window,fake,deps),"m",pair(book,window))


def test_reuse_requires_matching_focus_full_evidence_and_repeated_directed_edge():
    from dataclasses import replace
    from .test_chapter_arguments import read
    book,records,_,_,build = example()
    job, = build()[0].values()
    w = job[0]
    third = setup()[1][2].proof
    wider = replace(w,refs=w.refs+(third,),packets=w.packets+("third",))
    assert aa.covers(w,wider)
    for changed in (dict(snapshot="stale"), dict(group="cross_chapter"), dict(first=1),
                    dict(anchor=0),dict(refs=wider.refs[::-1]),dict(context=frozenset()),
                    dict(packets=wider.packets[::-1]),dict(drafts=("new",))):
        assert not aa.covers(w,replace(wider,**changed))
    sources = {r["id"]:aa.context_reread.sources(book,r) for r in records}
    sources["third"] = {"third",third["id"],"wider_context"}
    saved = {}

    def prior(*off):
        return aa.prior_reading(book,job,wider,"m",saved.get,sources,withdrawn=set(off))

    def save(v,i=0):
        result = read(book,wider,v,i=i)
        saved[result["input"]] = result
        return result["input"]

    assert prior() is None
    a = save(0)
    assert prior() is None
    save(1,2)
    assert prior() is None
    save(0,2)
    assert prior() is None
    save(0)
    save(1)
    result = prior()
    assert result["focus"]==w.key() and result["related"]["source"]["window"]==wider.key()
    assert result["narrow_answer"] is False and result["academic_acceptance"] is None
    for revoked in ["wider_context",wider.key(),third["id"],a,result["repeated"][0]["links"][0]]:
        with pytest.raises(ValueError):
            prior(revoked)

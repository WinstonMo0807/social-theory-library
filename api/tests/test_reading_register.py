import pytest

from catalog.services.academic_reading import digest
from catalog.services.research import reading_register as rr
from .test_academic_reading import guard
from .test_book_compilation import prepare
from .test_chapter_lookups import prepare as paragraphs


def inputs():
    (book,plan,atlas,queue,history),raw,records = prepare()
    ledger = rr.bc.rp.project(queue,atlas,history,{h:digest(v) for h,v in raw.items()})
    part = dict(edition=book.source["edition"],entry=rr.bc.edition_entry(book,ledger,records),
                queue=digest(queue),legacy=digest(history),summary=rr.bc.summarize(atlas,queue,ledger,records))
    store = {digest(t):t for t in (queue,atlas,history,ledger)}
    def fetch(handle,stamp=None):
        return raw[handle] if stamp else store[handle]
    return book,plan,part,records,fetch,guard


def test_every_initial_line_including_no_draft_and_missing_context():
    args = inputs()
    book,_,part = args[:3]
    index = rr.collect(*args)
    assert "家庭劳作" not in str(index) and "劳动分工" not in str(index)
    totals = rr.summary(index)
    assert totals["初读"]==8 and totals["已二读"]==1 and totals["仅初读"]==7
    assert totals["跨页"]==1 and totals["有引据"]==1
    def select(query):
        return list(rr.cards(book,part,index,query,guard))
    everything = select("")
    assert len(everything)==8 and sum(len(v["evidence"]) for v in everything)==18
    assert len(select("#仅初读"))==7 and not select("#仅初读 #有引据")
    assert not select("机器拟问劳动分工")
    cross, = select("#仅初读 #跨页 家庭劳作")
    ref,_ = cross["evidence"][0]
    assert book.verify(ref)==["研究家庭","劳作如何分工？"]
    assert len(select("#引语"))>=1
    assert len(select("#标题"))==3
    assert len(select("#有引据"))==1
    assert "未核定发言者" in select("#有引据")[0]["text"]
    assert rr.filters("  #限定 #仅初读  两 词 ")==({"限定","仅初读"},"两 词")
    with pytest.raises(ValueError):
        select("#未批准")


@pytest.mark.parametrize("bad",["source","scope","pointer","second","answer"])
def test_no_stale_or_wrong_edition_lines(bad):
    args = inputs()
    book,_,part,records,fetch,_ = args
    index = rr.collect(*args)
    if bad=="source":
        index["snapshot"]="old"
    elif bad=="scope":
        part["edition"]="unrelated"
    elif bad=="pointer":
        index["rows"][0][4][0][2]-=1
    elif bad=="second":
        records[0]["coverage"][0]["label"]="引述"
    else:
        handle,stamp = next(iter(fetch(part["entry"]["ledger"])["replies"].items()))
        fetch(handle,stamp)["input"]="old"
    with pytest.raises(ValueError):
        if bad in ("second","answer"):
            rr.collect(*args)
        else:
            list(rr.cards(book,part,index,"",guard))


def test_detect_heading_intersection_and_do_not_call_a_quotation_authorial():
    text = "第一章家庭劳作。甲说：“这是邻村的做法。”"
    h = [dict(id="chapter",page=1,start=0,order=1,length=3,kind="chapter")]
    book,plan,atlas,queue = paragraphs([text],h)
    first,quote = rr.bc.rp.rq.reopen(book,plan,atlas,queue,0,"m",guard)
    run = atlas["runs"][0]
    assert rr.heading_use(book,first.proof,run["title"])=="题文"
    assert rr.heading_use(book,quote.proof,run["title"]) is None
    cell = dict(id=quote.proof["id"],label="引述",uses=[["a","supports","ref"]])
    tags,_ = rr.marks(book,run,quote,"引述",cell,{"a":"作者"})
    assert "引语" in tags and "归属" in tags
    for role,voice in [("qualifies","作者"),("supports","被引学者")]:
        cell["uses"][0][1] = role
        assert "归属" not in rr.marks(book,run,quote,"引述",cell,{"a":voice})[0]
    assert not rr.CONTENTS.search("访问点共 39 个。")
    assert rr.CONTENTS.search("第二章…… 32")


def test_register_is_bound_to_active_reading_knowledge_and_layout():
    scope = dict(source="s",knowledge="k",layout="l")
    value = dict(scope=scope,rules=rr.rules(),publication=False,academic_acceptance=None)
    state = dict(scope=scope,state=rr.VERSION,rules=rr.rules(),checkpoint=digest(value))
    read = {digest(value):value}.get
    assert rr.available(state,scope,read)==value
    assert rr.available({},scope,read) is None
    for k in scope:
        assert rr.available(state,dict(scope,**{k:"later"}),read) is None
    assert rr.available(dict(state,rules="old"),scope,read) is None
    with pytest.raises(ValueError):
        rr.available(state,scope,lambda _:dict(value,publication=True))

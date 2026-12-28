from copy import deepcopy
import pytest

from catalog.services.retrieval import report_origin as ro, report_book as rb
from catalog.services.retrieval import report_introduction as lead
from .test_academic_reading import guard,volume,digest
from .test_continuous_reading import family,answer
from .test_reported_passages import compile_rows


def sample(book, **changes):
    records,_,_=compile_rows(book)
    plan=book.plan(guard,32)
    atlas=dict(plan=digest(plan),snapshot=book.snapshot,runs=[run for _,run,_ in family(book)])
    (row,context), = ro.contexts(book,plan,atlas,records,guard)
    req=ro.request(book,row,context,"m")
    values=dict(发言="张三",角色="被引学者",出处="例说",限定="仅限于甲地",回应="我不同意")
    values.update(changes)
    trial=ro.bind(book,row,context,"m",answer(req,values))
    return row,context,trial


def test_context_cannot_cross_a_heading_or_unreadable_page():
    book=volume("此前。张三说：“仅限于甲地。”","","我不同意。",headings=[
        dict(id="a",page=1,start=3,order=0)])
    r,ctx,trial=sample(book)
    assert book.verify(ctx["before"])==["张三说："] and ctx["after"] is None
    assert trial["status"]==dict(actor="unique",condition="unique",work="absent",response="absent")
    assert trial["agreement"]=="same_form" and not trial["speaker_verified"]


def test_locates_are_exact_after_whitespace_and_preserve_multiple_matches():
    book=volume("张\n","三在《例说》中说：“仅限于甲地。”我不同意。")
    r,ctx,v=sample(book)
    assert v["agreement"]=="context_only"
    assert book.verify(v["refs"]["actor"])==["张\n","三"]
    assert all(v["status"][k]=="unique" for k in v["status"])
    assert ro.locate(book,"张三",[ctx["before"],ctx["before"]])==("multiple",None)
    assert ro.locate(book,"张\u3000三",[ctx["quote"]])==("absent",None)
    assert ro.locate(book," ",[ctx["before"]])==("empty",None)
    assert ro.locate(book,"仅限于甲地",[ctx["after"]])==("absent",None)
    before=rb.review_graph(book,r,ctx,v)
    assert len(before.nodes)==3 and not before.collection(kind="reading_lead")
    for k in v["dependencies"]+[r["id"]]:
        after=rb.review_graph(book,r,ctx,v,withdrawn=[k])
        assert v["id"] not in after.nodes
        assert set(before.nodes)-set(after.nodes)==before.affected([k])
    assert len(rb.review_graph(book,r,ctx,v,withdrawn=[v["refs"]["work"]["id"]]).nodes)==2


def test_unresolved_is_not_inferred_from_a_name_in_the_quote():
    book=volume("受访者回答：“张三说过他反对。”")
    r,ctx,v=sample(book)
    assert v["status"]["actor"]=="absent" and "actor" not in v["refs"]
    assert v["voice"]=="未明" and v["suggested_role"]=="被引学者"
    assert not v["retrieval_eligible"] and not v["publication_eligible"]
    corrupted=deepcopy(v)
    corrupted["voice"]="被引学者"
    with pytest.raises(ValueError,match="modified_review"):
        rb.review_graph(book,r,ctx,corrupted)


def test_literal_query_checks_only_quoted_words_and_literal_actor():
    book=volume("张三说：“仅限于","甲地。”我不同意。")
    r,ctx,v=sample(book)
    assert list(rb.selected(book,[r],"于甲","张三",guard))==[(0,r)]
    for query,actor in (("同意",""),("张三",""),("甲地","我"),("","张")):
        assert not list(rb.selected(book,[r],query,actor,guard))
    assert not list(rb.selected(book,[r],"","",guard,target="foreign"))


@pytest.mark.parametrize("bad",[[True,"e","fake"], [0,"foreign","fake"],[-1,"e","fake"],"e",["1"]])
def test_request_identity_binds_scope_and_resume_offset(bad):
    cursor=rb.cursor("query","e",3)
    payload=[3,"e",cursor["stamp"]]
    assert rb.resume(payload,"query",["e","e2"])==(0,4)
    with pytest.raises(ValueError,match="stale_cursor"):
        rb.resume(payload,"different",["e","e2"])
    with pytest.raises(ValueError,match="stale_cursor"):
        rb.resume(bad,"query",["e","e2"])


@pytest.mark.parametrize("prefix,subjects,listeners",[
    ("受访者对我说：",["受访者"],["我"]),
    ("他向李四说：",["他"],["李四"]),
    ("张三在外地说：",[],[]),
    ("可以说：",[],[]),
    ("正如李四所说：",["李四"],[]),
])
def test_unverified_subject_is_distinct_from_addressee(prefix,subjects,listeners):
    book=volume("上文。"+prefix+"“仅限于甲地。”")
    r,ctx,_=sample(book)
    item=lead.inspect(book,r,ctx)
    def values(kind):
        return ["".join(book.verify(f["ref"])) for f in item["fields"] if f["kind"]==kind]
    assert values("subject")==subjects and values("recipient")==listeners
    assert not item["speaker_verified"] and not item["retrieval_eligible"]
    assert item["id"] in lead.graph(book,r,ctx,item).nodes
    for k in item["refs"]:
        assert item["id"] not in lead.graph(book,r,ctx,item,withdrawn=[k]).nodes


def test_title_before_quotation_may_span_pages_but_is_not_a_confirmed_source():
    book=volume("《别的书》是上文。某人在《本","书》中指出：“说法。”")
    r,ctx,_=sample(book)
    item=lead.inspect(book,r,ctx)
    title,=[f["ref"] for f in item["fields"] if f["kind"]=="title"]
    assert book.verify(title)==["《本","书》"]
    with pytest.raises(ValueError,match="altered_introduction"):
        lead.graph(book,r,ctx,dict(item,speaker_verified=True))

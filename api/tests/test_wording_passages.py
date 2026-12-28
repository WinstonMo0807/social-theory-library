from types import SimpleNamespace
import copy
import pytest

from catalog.services.retrieval import term_navigation as nav, wording_passages as wp, reading_extent
from .test_academic_reading import volume, guard


def spoken(v, end=None):
    text = v.pages[0].text[:end]
    source = v.evidence([(1, 0, len(text))])
    candidate, = wp.speech.inspect(v, source, ["甲某"])
    spans = {k:[r["segments"][0]["start"], r["segments"][0]["end"], r["id"]]
             for k,r in candidate["evidence"].items()}
    return dict(kind="speech_location", state="machine_candidate", id=candidate["id"],
                page=1, range=[0,len(text)], flags=[], hints=["","转述"], spans=spans)


def read(v, row, label):
    uid, spans = row["roles"][label]
    ref = v.evidence(spans)
    assert uid == ref["id"]
    return "".join(v.verify(ref))


def named(v, n=1):
    hit = wp.context_names.catalog(v, guard)["pages"][0][-1][0]
    return wp.reading(v,n,hit)


def test_boundaries_across_pages_without_inventing_continuity():
    v = volume("这句结束。本文所谓", "的例子是所谓“家庭”。其他。")
    row = named(v,2)
    assert read(v,row,"context") == "本文所谓的例子是所谓“家庭”。"
    assert {"physical_join","unknown_voice"} <= set(row["flags"])
    assert read(v,row,"term") == "家庭" and not row["speech"]
    v = volume("所谓“家户”仅限于", "共同生活者。另有材料。")
    r = named(v)
    assert read(v,r,"context") == "所谓“家户”仅限于共同生活者。"
    assert "context.condition" in r["roles"]
    v = volume("所谓“家户”", "  ", "不属于此种情形。")
    r = named(v)
    assert read(v,r,"context") == "所谓“家户”" and "open_right" in r["flags"]
    assert not r["publication_eligible"] and not r["retrieval_eligible"]


def test_separate_reaction_negation_and_claim():
    v = volume("甲某认为，所谓“家庭”仅限于共同生活者，但我并不同意这种概括。")
    node = spoken(v)
    r = wp.reading(v,1,voices=[node])
    assert read(v,r,"speaker") == "甲某"
    assert read(v,r,"proposition") == "所谓“家庭”仅限于共同生活者"
    assert "proposition.condition" in r["roles"] and "proposition.negation" not in r["roles"]
    assert "并不同意" in read(v,r,"reply") and "reply.negation" in r["roles"]
    names = wp.context_names.catalog(v,guard)
    chapter = wp.compile_book(v,names,dict(edition="e",revision="ed-v",approved=False,nodes=[node]),guard)
    speech, name = chapter["rows"]
    assert chapter["counts"]["naming"] == chapter["counts"]["speech"] == 1
    assert name["speech"] == node["id"]
    graph = wp.network([speech,name])
    assert len(graph.affected([node["spans"]["speaker"][2]])) == 4
    assert len(graph.backlinks(speech["id"])) == 2
    for token in [node["id"],speech["id"],r["roles"]["reply"][0]]:
        assert not wp.network([speech,name], [token]).nodes
    assert len(wp.network([speech,name], [name["origin"]]).nodes) == 2
    with pytest.raises(ValueError):
        wp.network([name])
    broken = copy.deepcopy(node)
    broken["spans"]["speaker"][0] += 1
    with pytest.raises(ValueError):
        wp.reading(v,1,voices=[broken])


def test_opinion_after_quoted_text_is_separate_even_on_next_page():
    v = volume("甲某写道：“这并不能解释变化。”","但我同意他的另一项判断。另起。")
    r = wp.reading(v,1,voices=[spoken(v)])
    assert read(v,r,"proposition").endswith("。”")
    assert read(v,r,"reply") == "但我同意他的另一项判断。"
    assert "physical_join" in r["flags"]
    assert "reply.negation" not in r["roles"] and "proposition.negation" in r["roles"]


def test_nested_and_truncated_flags_no_promotion():
    v = volume("甲某写道：“所谓‘团体’需要再分析。”")
    r = named(v)
    assert "nested" in r["flags"] and "unknown_voice" in r["flags"]
    r = named(volume("甲"*650+"所谓“群体”"+"乙"*650))
    assert {"open_left","open_right"} <= set(r["flags"])
    assert "nested" not in r["flags"]
    with pytest.raises(ValueError):
        wp.network([dict(r,state="reviewed")])


def test_no_inference_from_adjacent_speaker():
    v = volume("甲某说：“我支持这一点。”所谓“团体”另有含义。")
    n = spoken(v, v.pages[0].text.index("所谓"))
    hit = wp.context_names.catalog(v,guard)["pages"][0][-1][0]
    r = wp.reading(v,1,hit,[n])
    assert "unknown_voice" in r["flags"] and r["speech"] is None
    assert "speaker" not in r["roles"] and read(v,r,"context") == "所谓“团体”另有含义。"


def test_literal_only_scope_and_covering_proof():
    assert nav.quoted_terms("家户 ‘家庭”") == []
    assert nav.quoted_terms("“家庭”和「家庭」") == ["家庭"]
    v = volume("前文。所谓“家庭”要分开。")
    v.source.update(scope="scope",access="open")
    part = wp.context_names.catalog(v,guard)
    seen = []
    def lookup(k):
        seen.append(k)
        return part
    allowed = {"e":dict(v.source,kw=1)}
    assert not list(nav.frames("家庭",allowed,lookup,guard)) and not seen
    frame, = nav.frames("关于“家庭”",allowed,lookup,guard)
    assert seen == ["e"]
    p = v.pages[0]
    page = SimpleNamespace(pk=p.key,document_revision_id="rev",page_number=1,
                           content_hash=p.checksum,text=p.text)
    assert nav.bind(frame,page) == "所谓“家庭”"
    page.text += "！"
    with pytest.raises(ValueError):
        nav.bind(frame,page)
    def ref(n,a,b):
        return dict(edition="e",revision="rev",asset="a",segments=[dict(page_number=n,start=a,end=b)])
    assert nav.covering(frame,dict(wrong=ref(2,0,12),miss=ref(1,4,12))) is None
    assert nav.covering(frame,dict(short=ref(1,3,10),long=ref(1,0,12))) == "long"
    with pytest.raises(ValueError):
        nav.covering(frame,dict(unrelated=dict(ref(1,0,12),revision="old")))
    with pytest.raises(ValueError):
        list(nav.frames("“家庭”",{"e":dict(v.source,access="other")},lookup,guard))


def test_supplement_exposes_displacement_does_not_mutate_c():
    ranking = list(range(20))
    extra = nav.supplement(ranking,[2,21,21,23,24,25])
    assert extra["ordered"][:4] == [2,21,23,24]
    assert extra["added"] == [21,23,24] and extra["displaced"] == [17,18,19]
    assert ranking == list(range(20)) and nav.supplement(ranking,[])["ordered"] == ranking


def test_alternate_page_read_does_not_move_the_focus_or_extend_the_voice():
    v = volume("前一条。仅在这里，\n\n所谓“家户”\n\n不包括亲属。后一条。")
    p = v.pages[0]
    page = SimpleNamespace(pk=p.key,document_revision_id="rev",page_number=1,
                           content_hash=p.checksum,text=p.text)
    row = named(v)
    saved = copy.deepcopy(row)
    uid, spans = reading_extent.extension(page,"rev",row)
    ref = v.evidence(spans)
    assert ref["id"] == uid and v.verify(ref) == ["仅在这里，\n\n所谓“家户”\n\n不包括亲属。"]
    assert row == saved and row["speech"] is None
    with pytest.raises(ValueError):
        reading_extent.extension(page,"prior",row)
    row["roles"]["naming"][0] = "other"
    with pytest.raises(ValueError):
        reading_extent.extension(page,"rev",row)

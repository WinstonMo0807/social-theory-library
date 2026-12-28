from copy import deepcopy

import pytest

from catalog.services.research import book_review as review, book_knowledge
from .test_ordered_compilation import setup, bind, guard


def sample():
    book,rows,packet,raw = setup()
    other = dict(raw, 释义="档案缺失能否推断相同？", 范围="", 依据=["3"], 反证=["2"], 限定=[], 举例=[])
    record = bind(book,rows,packet,raw,other)
    keys = [entry["unit"]["id"] for entry in record["entries"]]
    assert len(keys)==2
    return book, record, keys


def test_shared_original_retains_conflicting_roles_without_merging_interpretations():
    book, record, keys = sample()
    index = review.EditionReview(book,[record],keys,guard)
    assert len(list(index.groups("shared"))) == 2
    pid, group = next(index.groups("roles"))
    assert group == tuple(keys)
    card, cross_page = index.cards("roles","",guard)
    assert "举例〔1〕" in cross_page["text"] and "依据〔1〕" in cross_page["text"]
    assert len(cross_page["evidence"][0][0]["segments"]) == 2
    assert "依据〔1〕" in card["text"] and "反证〔1〕" in card["text"]
    refs = [p["id"] for p,_ in card["evidence"]]
    assert refs[0]==pid and len(refs)==len(set(refs))
    assert all(e["unit"]["statement"] in card["text"] for e in record["entries"])
    assert len(list(index.cards("shared","村落没有档案",guard)))==2
    assert not list(index.cards("all","正文中没有的措辞",guard))
    assert list(index.groups("scope"))==[(None,(keys[1],))]
    assert list(index.groups("revisit"))==[(None,tuple(keys))]
    with pytest.raises(ValueError,match="unknown_filter"):
        list(index.groups("bad"))


def test_withdrawn_draft_disappears_from_search_group_and_text():
    book, record, keys = sample()
    first, second = record["entries"]
    index = review.EditionReview(book,[record],keys[:1],guard)
    assert not list(index.groups("shared")) and not list(index.groups("scope"))
    assert not list(index.cards("all",second["unit"]["statement"],guard))
    card, = index.cards("all","",guard)
    assert first["unit"]["statement"] in card["text"]
    assert second["unit"]["statement"] not in card["text"]
    assert not list(review.EditionReview(book,[record],set(),guard).cards("all","",guard))


@pytest.mark.parametrize("case",["role","parent","voice","output","repeated"])
def test_reject_different_uses_and_silent_approval(case):
    book, record, keys = sample()
    row = deepcopy(record)
    entry = row["entries"][0]
    if case=="role":
        entry["selected"][0]["role"]="opposes"
    elif case=="parent":
        entry["selected"][0]["parent"]=dict(entry["selected"][0]["parent"],id="unknown")
    elif case=="voice":
        entry["unit"]["speaker_verified"]=True
    elif case=="output":
        entry["unit"]["publication_eligible"]=True
    else:
        row["entries"].append(entry)
    row["id"] = review.digest({k:v for k,v in row.items() if k!="id"})
    with pytest.raises(ValueError):
        review.EditionReview(book,[row],keys,guard)


def test_stale_knowledge_and_different_book_head_cannot_admit_drafts():
    assert review.KNOWLEDGE==book_knowledge.VERSION and review.STATUS==book_knowledge.STATUS
    counts=dict(active=1,drafts=2)
    branch=dict(state="private_compilation",checkpoint="one",counts=counts)
    report=dict(state="private_only",version=review.KNOWLEDGE,source="one",counts=counts,
                result=dict(version=review.KNOWLEDGE,units={"available":"unit"}))
    head = dict(state="private_only",checkpoint=review.digest(report),counts=counts)
    assert review.active(branch,head,report)=={"available"}
    for other, book, state in [(report,dict(branch,checkpoint="two"),head),
                              (report,branch,dict(head,checkpoint="new")),
                              (dict(report,state="published"),branch,head)]:
        with pytest.raises(ValueError,match="stale_knowledge"):
            review.active(book,state,other)

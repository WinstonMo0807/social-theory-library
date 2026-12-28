import pytest

from catalog.services.retrieval import review_cues as cues
from .test_academic_reading import volume


def test_separate_interpretations_on_repeated_words_across_pages():
    first="只有在甲地，"
    second="只有在乙地。"
    b=volume(first+"只有",second[2:])
    parent=b.evidence([(1,0,len(first)+2),(2,0,len(second)-2)])
    left=b.evidence([(1,0,len(first))])
    right=b.evidence([(1,len(first),len(first)+2),(2,0,len(second)-2)])
    gap,=cues.selection_gaps(b,parent,[left])
    assert gap["coverage"]=="outside" and gap["kind"]=="condition"
    assert b.verify(gap["ref"])==["只有","在"]
    assert gap["parent"]==parent["id"]
    assert not any(gap[k] for k in ("speaker_verified","publication_eligible","retrieval_eligible"))
    reverse,=cues.selection_gaps(b,parent,[right])
    assert b.verify(reverse["ref"])==["只有在"] and reverse["ref"]!=gap["ref"]
    assert not cues.selection_gaps(b,parent,[left,right])
    assert not cues.selection_gaps(b,parent,[])


def test_joined_and_discontinuous_clauses():
    b=volume("只有在此地。")
    span=lambda x,y:b.evidence([(1,x,y)])
    parent=span(0,6)
    assert not cues.selection_gaps(b,parent,[span(2,4),span(0,2)])
    assert not cues.selection_gaps(b,parent,[span(0,2),span(1,3)])
    gap,=cues.selection_gaps(b,parent,[span(0,1),span(2,4)])
    assert gap["coverage"]=="partial" and b.verify(gap["ref"])==["只有在"]


def test_identical_words_outside_parent_or_different_revision_rejected():
    b=volume("并非甲。并非甲。")
    parent=b.evidence([(1,0,4)])
    other=volume(b.pages[0].text,rev="other")
    for ref in [b.evidence([(1,4,8)]),other.evidence([(1,0,4)])]:
        with pytest.raises(ValueError):
            cues.selection_gaps(b,parent,[ref])


@pytest.mark.parametrize("text,kind",[
    ("除了可能性以外，除非另有说明。","condition"),
    ("It holds only if x, unless y.","condition"),
    ("并非甲，也并非乙。","negation"),
    ("译者注与编者注","note"),
    ("受访者甲与受访者乙","speaker"),
    ("既有质疑，也有反驳。","objection"),
    ("他写道，另有人主张。","reported")])
def test_original_trigger_preserved_and_next_position_visible(text,kind):
    before=cues.offsets(text)
    after=cues.selection_offsets(text)
    assert set(before)<=set(after)
    assert len([x for x in before if x[0]==kind])==1
    assert len([x for x in after if x[0]==kind])==2
    assert after==sorted(set(after),key=lambda t:(t[1],t[2],t[0]))

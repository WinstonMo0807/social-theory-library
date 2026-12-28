from copy import deepcopy

import pytest

from catalog.services.academic_links import MentionIndex
from catalog.services.academic_reading import digest
from catalog.services.retrieval import attribution_scope as scope
from .test_academic_reading import volume, guard


def vocabulary():
    terms = [("谢明","1"),("谢明","2"),("梁蕊","3"),("Francis Ray","4"),("梁瑾","5")]
    index = MentionIndex({"entries":[dict(key=str(i),target=uid,kind="person",term=v)
                                      for i,(v,uid) in enumerate(terms)]})
    return scope.Forms(index)


def excerpt(text,row,k):
    return text[slice(*row["spans"][k])]


def test_listener_and_rebuttal_are_not_the_reported_voice():
    text="梁蕊对梁瑾说：“同业团体不必然团结。”，但梁瑾反驳了这点。"
    a,b=scope.turns(text,vocabulary())
    assert a["mode"]=="quoted" and b["mode"]=="reply"
    assert excerpt(text,a,"recipient")=="梁瑾"
    assert excerpt(text,a,"actor")=="梁蕊" and excerpt(text,b,"actor")=="梁瑾"
    assert "反驳" not in excerpt(text,a,"words")
    x=text.index("同业")
    assert scope.proposed_name(text,[a,b],x,x+2)=="梁蕊"
    assert not scope.proposed_name(text,[a,b],x,len(text))
    assert not scope.proposed_name(text,[a,b],text.index("梁瑾"),text.index("梁瑾")+2)


def test_negating_a_report_is_not_the_same_as_reported_negation():
    forms=vocabulary()
    for text,blocked in [("梁蕊不曾主张社区必然衰落。",True),("梁蕊主张社区并不必然衰落。",False)]:
        r,=scope.turns(text,forms)
        i=text.index("社区")
        assert ("check" in scope.categories(r))==blocked
        assert ("denial" in r["spans"])==blocked
        assert scope.proposed_name(text,[r],i,i+2)==("" if blocked else "梁蕊")
        if not blocked:
            assert "negation" in r["spans"]


@pytest.mark.parametrize("text",[
    "谢明指出社会组织各有边界。",
    "本书认为社会组织各有边界。",
    "社会组织各有边界。",
    "梁蕊认为梁瑾主张社会组织各有边界。",
    "我们请梁蕊主张社会组织各有边界。",
    "梁蕊与梁瑾指出社会组织各有边界。",
    "如果梁蕊指出社会组织各有边界。",
    "她说：“社会组织各有边界。”",
    "教授指出社会组织各有边界。",
    "关于梁蕊的文章，社会组织各有边界。",
])
def test_no_person_by_default(text):
    x=text.index("社会")
    assert not scope.proposed_name(text,scope.turns(text,vocabulary()),x,x+2)


def test_never_infer_author_or_ambiguity_from_a_single_keyword():
    forms=vocabulary()
    assert not scope.turns("这本书讨论的学说，后来引起注意。",forms)
    unknown,=scope.turns("本文作者认为这不重要。",forms)
    assert "name" not in scope.categories(unknown)
    r,=scope.turns("受访者告诉我，成员数并不固定。",forms)
    assert "role" in scope.categories(r) and r["spans"]["recipient"]==[5,6]
    r,=scope.turns("梁蕊主张成员数未定。",forms,["entered"])
    assert "check" in scope.categories(r) and "name" not in scope.categories(r)


def test_english_speech_has_own_reaction_and_qualifier():
    forms=vocabulary()
    text="Francis Ray argues that access matters only if records survive, but we reject that reading."
    a,b=scope.turns(text,forms)
    assert excerpt(text,a,"actor")=="Francis Ray"
    assert "reject" not in excerpt(text,a,"words")
    assert excerpt(text,b,"actor")=="we" and "role" in scope.categories(b)
    assert b["mode"]=="reply"
    denied,=scope.turns("Francis Ray did not argue that solidarity faded.",forms)
    assert "denied" in denied["issues"]


def test_immutable_cross_page_name_graph_and_restore():
    book=volume("梁","蕊指出某些组织可能暂停；梁瑾质疑样本。")
    ref=book.evidence([[1,0,1],[2,0,len(book.pages[1].text)]])
    forms=vocabulary()
    turns=scope.turns("".join(book.verify(ref)),forms)
    assert len(turns)==2
    rows=[(ref,t) for t in turns]
    node=scope.record_id(book,*rows[0])
    fields=scope.parts(book,*rows[0])
    assert book.verify(fields["actor"])==["梁","蕊"]
    visible=scope.graph(book,rows,forms)
    assert len(visible.nodes)==4 and len(visible.collection(kind="wiki_block"))==2
    assert not visible.collection(kind="reading_lead")
    assert all(not v["speaker_verified"] and not v["retrieval_eligible"] for v in visible.nodes.values())
    for withdrawn in [node,fields["actor"]["id"],fields["words"]["id"]]:
        kept=scope.graph(book,rows,forms,[withdrawn])
        assert len(kept.nodes)==2 and node not in kept.nodes
    for withdrawn in [book.pages[1].key,book.source["revision"],ref["id"]]:
        assert not scope.graph(book,rows,forms,[withdrawn]).nodes
    assert scope.graph(book,rows,forms).nodes==visible.nodes
    with pytest.raises(ValueError):
        scope.graph(book,[(ref,dict(turns[0],kind="role"))],forms)


def test_bind_source_role_and_cursor_to_actual_revision():
    book=volume("梁蕊提出制度具有边界。")
    end=len(book.pages[0].text)
    coords=[[1,0,end]]
    ref=book.evidence(coords)
    atlas=dict(snapshot=book.snapshot,runs=[dict(start=[1,0],end=[1,end])],edition=book.source["edition"])
    forms=vocabulary()
    turn,=scope.turns(book.pages[0].text,forms)
    rec=[0,0,coords,ref["id"],[],[scope.record_id(book,ref,turn)]]
    table=dict(snapshot=book.snapshot,atlas=digest(atlas),version=scope.protocol(),lexicon=forms.lexicon,rows=[rec])
    scope.check_table(book,atlas,table,forms)
    assert scope.materialize(book,atlas,rec,forms)==(ref,[turn])
    assert scope.clip_relation(book,ref,ref,turn)=="includes"
    assert scope.clip_relation(book,ref,book.evidence([[1,4,7]]),turn)=="inside"
    assert scope.clip_relation(book,ref,book.evidence([[1,2,6]]),turn)=="partial"
    assert scope.clip_relation(book,ref,book.evidence([[1,0,4]]),turn)=="elsewhere"
    with pytest.raises(ValueError):
        scope.clip_relation(book,ref,book.evidence([[1,0,1],[1,3,5]]),turn)
    for i,v in [(0,1),(2,[[1,0,end-1]]),(3,"other"),(4,["nested"]),(5,[])]:
        row=deepcopy(rec)
        row[i]=v
        with pytest.raises(ValueError):
            scope.materialize(book,atlas,row,forms)
    with pytest.raises(ValueError):
        scope.check_table(book,atlas,dict(table,lexicon="updated"),forms)


def test_two_interlocutors_cannot_satisfy_one_filter():
    book=volume("梁蕊强调观点不能裹挟","读者；梁瑾反对禁止比较。")
    forms=vocabulary()
    end=len(book.pages[1].text)
    atlas=dict(snapshot=book.snapshot,runs=[dict(start=[1,0],end=[2,end])],edition=book.source["edition"])
    coords=[[1,0,len(book.pages[0].text)],[2,0,end]]
    ref=book.evidence(coords)
    turns=scope.turns("".join(book.verify(ref)),forms)
    row=[0,0,coords,ref["id"],[],[scope.record_id(book,ref,t) for t in turns]]
    table=dict(snapshot=book.snapshot,atlas=digest(atlas),version=scope.protocol(),lexicon=forms.lexicon,rows=[row])
    def seen(name,text):
        return list(scope.selected(book,atlas,table,forms,guard,"all",name,text))
    assert len(seen("梁蕊","裹挟读者"))==1
    assert not seen("梁瑾","读者") and not seen("梁蕊","禁止")
    assert len(seen("梁瑾","禁止"))==1
    assert not seen("","梁蕊") and not seen("","反对")

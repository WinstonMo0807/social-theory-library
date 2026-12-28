import copy
from pathlib import Path

import pytest

from catalog.services.retrieval import speaker_choice as sc


@pytest.fixture(autouse=True)
def trial_path(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))


def test_literal_returns_to_same_source_id_and_rejects_an_invented_name():
    from d2_voice_inputs import display
    packet,shape=sc.sr.packet("徐原指出，制度的维持需要付出成本。",people=["徐原","周恒"])
    previous=copy.deepcopy((packet,shape))
    assert sc.render(packet,shape,"identifier")==(
        sc.sr.INSTRUCTION,display(packet,shape,"options"),shape)
    prompt,data,schema=sc.render(packet,shape,"literal")
    assert "姓名原文" in prompt and data["people"]==["徐原"]
    assert schema["properties"]["speaker"]["enum"]==["0","徐原"]
    assert (packet,shape)==previous
    raw=dict(kind="理论命题",voice="被引学者",mode="转述",polarity="肯定",attitude="未明",
             speaker="徐原",limit=0,limit_kind="未明",statement="徐原指出制度的维持有成本。")
    assert sc.decode(packet,shape,"literal",raw)==dict(raw,speaker="p0")
    assert sc.decode(packet,shape,"literal",dict(raw,speaker="0"))["speaker"]=="0"
    with pytest.raises(ValueError):
        sc.decode(packet,shape,"literal",dict(raw,speaker="周恒"))
    with pytest.raises(ValueError):
        sc.decode(packet,shape,"identifier",raw)
    assert len({sc.call_key(packet,shape,arm,"m",source) for arm in sc.ARMS for source in ("a","b")})==4


def test_controls_are_new_balanced_and_do_not_reveal_targets():
    from d2_choice_pairs import cases
    import d2_voice_control as old
    import d2_voice_validation as prev
    previous={t for _,pairs in [*old.contrasts(),*prev.cases()] for t,_ in pairs}
    seen=set()
    for _,people,items in cases():
        for text,label in items:
            assert text not in previous|seen
            seen.add(text)
            packet,shape=sc.sr.packet(text,people=people)
            assert set(packet["people"].values())==set(people)
            assert label["speaker"] in ("",*people)
            for arm in sc.ARMS:
                _,body,_=sc.render(packet,shape,arm)
                assert set(body)=={"focus","before","after","people","可选值"}
                assert "".join(x for _,x in body["focus"])==text
    assert len(seen)==12


def test_assigned_and_unselected_are_different_errors():
    r=sc.field_counts([dict(id=i,expected=dict(speaker=a),observed=dict(speaker=b))
                       for i,(a,b) in enumerate([("季川","季川"),("季川",""),("季川","余"),("","余"),("","")])])
    assert r==dict(count=5,exact=2,named=3,correct=1,missing=1,substituted=1,
                   negative=2,assigned=1,errors={"speaker":3})


def test_short_lease_applies_only_to_the_trial_request():
    from d2_choice_run import BriefStream
    from types import SimpleNamespace
    original=dict(keep_alive="60s",messages=["unchanged"],format={})
    client=BriefStream(SimpleNamespace(stream=lambda method,path,json:json))
    assert client.stream("POST","/api/chat",json=original)==dict(original,keep_alive="5s")
    assert original["keep_alive"]=="60s"
    with pytest.raises(ValueError):
        client.stream("POST","/api/other",json=original)


def fixture_positions():
    from tests.test_academic_reading import volume,guard
    from catalog.services.academic_links import MentionIndex
    from catalog.services.academic_reading import Volume
    from catalog.services.academic_wiki import verify_withdrawal
    from catalog.services.retrieval import scholarly_context as ctx
    from d2_speech import edition
    book=volume("许原认为普遍的核算标准无法说明地方群体对不同类别劳动的估计。",
                "我们考察了许原关于群体和交换的著作以及其他人在同一时期的研究。")
    book=Volume(dict(book.source,scope="edition:e:ed-v",access="open",asset="00000000-0000-0000-0000-000000000004",
                     rev="00000000-0000-0000-0000-000000000005"),book.pages,[])
    terms=MentionIndex(dict(entries=[dict(key="a",kind="person",term="许原",target="person-1",role="canonical")]))
    postings=terms.scan(book,guard)
    guide=ctx.compile_guide(book,terms,postings,guard)
    wiki,_=verify_withdrawal(book,terms.resolved(book,postings,guard))
    report=edition(book,guide,wiki,terms.entries,guard)
    return book,guide,wiki,report,terms.entries,guard


def test_person_position_uses_verified_wiki_anchor_and_retracts_locally():
    from catalog.services.retrieval import speaker_index as si
    from d2_choice_books import new_sample,pair_positions
    args=fixture_positions()
    index=si.compile_volume(*args)
    allowed={"e":dict(index["source"],title="本地书目名称")}
    lex=index["lexicon"]
    one,two=si.collect([index],allowed,lex)
    assert one["category"]=="report" and two["category"]=="mention"
    assert list(si.collect([index],{},lex))==[]
    assert not list(si.collect([index],allowed,lex,term_keys={"unknown"}))
    assert si.validate_graph([one,two])==5
    for ref in si.dependencies(one):
        assert list(si.collect([index],allowed,lex,withdrawn=[ref]))==[two]
    assert len(list(si.collect([index],allowed,lex)))==2
    with pytest.raises(ValueError):
        list(si.collect([index],{"e":dict(allowed["e"],rev="other")},lex))
    with pytest.raises(ValueError):
        list(si.collect([index],{"e":dict(allowed["e"],access="other")},lex))
    with pytest.raises(ValueError):
        list(si.collect([index],allowed,"other"))
    samples=[new_sample(args[0],x,["许原"],set(),set()) for x in (one,two)]
    assert pair_positions(samples)==[samples]
    assert not pair_positions([samples[0],dict(samples[1],term="other")])
    assert not new_sample(args[0],one,["许原"],{one["proof"]},set())
    assert not new_sample(args[0],two,["许原"],set(),{samples[1]["text"]})


def test_no_pair_can_be_fabricated_by_switching_wiki_or_speaker_ranges():
    from catalog.services.retrieval import speaker_index as si
    args=fixture_positions()
    args[3]["nodes"][0]["spans"]["speaker"][1]+=1
    with pytest.raises(ValueError):
        si.compile_volume(*args)
    args=fixture_positions()
    args[2]["entries"][0]["locations"][0]["proof"]="stale"
    with pytest.raises(ValueError):
        si.compile_volume(*args)


def test_speaker_term_in_utterance_and_in_later_response_are_distinct(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    from context_desk import topic_location
    text="江原说：分类是地方性的，但我不同意这种方法。"
    start=303
    span=[start+4,start+text.index("，"),"ref"]
    position=dict(category="report",start=start,end=start+len(text),frames=[dict(spans=dict(proposition=span))])
    assert topic_location(position,text,"地方性")=="inside"
    assert topic_location(position,text,"不同意")=="outside"
    assert topic_location(position,text,"江原")=="outside"
    assert topic_location(position,text,"地方政策") is None
    assert topic_location(dict(position,category="ambiguous"),text,"地方性")=="context"
    with pytest.raises(ValueError):
        topic_location(position,text[:-1],"地方性")


def test_name_expansion_checks_each_destination_not_only_the_query(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import context_desk as desk
    entries={
        "a":dict(term="明川",kind="person",target="1"),
        "b":dict(term="明川",kind="person",target="2"),
        "c":dict(term="许明川",kind="person",target="1"),
        "d":dict(term="M. Chuan",kind="person",target="1"),
        "e":dict(term="M.Chuan",kind="person",target="2"),
        "f":dict(term="远山",kind="person",target="1"),
        "g":dict(term="远 山",kind="work",target="1"),
        "h":dict(term="未明",kind="person",target="None"),
    }
    conflicts=desk.ambiguous_forms(entries)
    assert desk.resolve_forms(entries,"许明川",True,conflicts)==({"c","d"},False,True)
    assert desk.resolve_forms(entries,"明川",True,conflicts)==({"a","b"},True,False)
    assert desk.resolve_forms(entries,"未明",True,conflicts)==({"h"},True,False)
    assert desk.resolve_forms(entries,"许明川",False,conflicts)==({"c"},False,False)
    assert desk.resolve_forms(entries,"未收录",True,conflicts)==(set(),False,False)


def test_ambiguous_person_location_precedes_filter_and_paging(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    from types import SimpleNamespace
    from catalog.services.retrieval import speaker_index as si
    import context_desk as desk
    args=fixture_positions()
    volume=si.compile_volume(*args)
    entries=dict(args[4],b=dict(term="许原",kind="person",target="person-2"))
    index=SimpleNamespace(entries=entries,fingerprint=volume["lexicon"])
    originals=volume["positions"][:]
    volume["positions"] += [dict(row,term="b",identity="person-2") for row in originals]
    report=dict(guide=desk.MANIFEST,speech=desk.SPEECH,scope="current",lexicon=index.fingerprint,
                approved=False,books={"e":"revision"},code=desk.sha256(Path(si.__file__).read_bytes()).hexdigest())
    monkeypatch.setattr(desk,"artifact",{desk.PERSON_INDEX:report,"revision":volume}.__getitem__)
    def run(role,keys,directory=None):
        return list(desk.person_rows(dict(scope="current"),{"e":volume["source"]},index,role,
                                     keys,lambda:None,directory=directory))
    directory={}
    rows=run("person_ambiguous",None,directory)
    assert len(rows)==len(run("person_all",{"a"}))==2 and all(r[-1]["identityConflict"] for r in rows)
    assert not run("person_report",{"a"}) and not run("person_mention",None)
    assert desk.name_cards(directory)[0]["ambiguous"]==2
    assert [p["category"] for p in originals]==["report","mention"]


def test_paired_initial_screen_does_not_load_models_and_personal_plans_are_disjoint(monkeypatch,tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import voice_review as vr
    monkeypatch.setattr(vr.desk,"BASE",tmp_path)
    assert vr.both_readings(None,None,None,None,None,None,None,None)==(None,None)
    positions=[(0,dict(edition="e"))]
    one,_=vr.progress(positions,"person-1","plan-a")
    two,_=vr.progress(positions,"person-1","plan-b")
    assert one!=two
    seen=[]
    def bound(plan,sample,arm,*_):
        seen.append(arm)
        return dict(voice="作者",mode="转述",polarity="未明",attitude="未明",speaker="0",
                    statement="未核",kind="待辨",limit=0),[],[]
    monkeypatch.setattr(vr,"check_arm",bound)
    first=bound(None,None,"fake")[0]
    a,b=vr.both_readings(None,None,None,None,dict(people={}),None,None,first)
    assert a==b and seen[1:]==list(sc.ARMS)

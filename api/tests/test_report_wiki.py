from copy import deepcopy
from types import SimpleNamespace

import pytest

from catalog.services.academic_reading import Volume, Page, digest
from catalog.services.academic_links import MentionIndex
from catalog.services.academic_wiki import verify_withdrawal
from catalog.services.retrieval import report_wiki, scholarly_context, speaker_index
from catalog.services.retrieval import speech_links, source_reading


@pytest.fixture(autouse=True)
def trial(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"evals/weknora"))


def example(number,work,text):
    from d2_speech import edition
    check=lambda:None
    ed=str(number)
    rev=f"00000000-0000-0000-0000-{number:012d}"
    src=dict(work=work,edition=ed,asset=rev,rev=rev,revision="publication-"+ed,pages=1,
             access="open",scope="version-"+ed)
    page=SimpleNamespace(pk=str(number),document_revision_id=rev,page_number=1,text=text,
                         content_hash=digest(text))
    book=Volume(src,[Page(1,page.pk,"1",text,digest(text))],[])
    index=MentionIndex(dict(entries=[dict(key="a",kind="person",term="许原",target="1",role="canonical")]))
    hits=index.scan(book,check)
    guide=scholarly_context.compile_guide(book,index,hits,check)
    wiki,_=verify_withdrawal(book,index.resolved(book,hits,check))
    frames=edition(book,guide,wiki,index.entries,check)
    volume=speaker_index.compile_volume(book,guide,wiki,frames,index.entries,check)
    assert len(volume["positions"])==1
    return book,page,volume["positions"][0],index.entries


def replies(book,p,n):
    proof=book.evidence([(1,p["start"],p["end"])])
    packet,shape=source_reading.prepare(book,proof,["许原"])
    raw=dict(voice="被引学者",mode="转述",speaker="0",polarity="否定",attitude="未明",
             limit=0,limit_kind="未明",kind="理论命题",statement="受条件限制，待复核")
    model=dict(test=n)
    key=digest([source_reading.VERSION,model,proof["id"],source_reading.INSTRUCTION,packet,shape])
    return speech_links.bind(book,proof,packet,raw,model,key,["许原"])


def test_group_after_filtering_cannot_invent_another_work_or_move_response_into_statement():
    a,x,p,entries=example(1,"w","许原认为，资源并不能说明这一差别，我反对这种归因。")
    b,y,q,_=example(2,"w","许原认为资源很重要，必须讨论其来源。")
    c,z,r,_=example(3,"v","许原认为资源无法决定政治制度的性质。")
    notes=report_wiki.Reports({"1":a.source,"2":b.source,"3":c.source},entries)
    notes.add(x,p)
    notes.add(y,q)
    assert not notes.view(across=True)[1]
    notes.add(z,r)
    _,rows=notes.view(across=True,phrase="资源")
    assert {p["id"],q["id"],r["id"]}==rows.keys()
    assert rows[p["id"]]["works"]==2 and rows[r["id"]]["locations"]==3
    assert "反对" in rows[p["id"]]["fields"]["reaction"]
    for outside in ("许原","认为","反对","政治制度"):
        assert not notes.view(across=True,phrase=outside)[1]
    for ref in speaker_index.dependencies(r)|{rows[r["id"]]["block"]}:
        assert not notes.view(across=True,withdrawn=[ref])[1]
        assert notes.view(withdrawn=[ref])[1].keys()=={p["id"],q["id"]}
    assert notes.view(across=True)[1]==rows


def test_two_models_cannot_create_a_second_source_or_retain_withdrawn_readings():
    book,page,p,entries=example(1,"w","许原认为，资源并不能说明这一差别，我反对这种归因。")
    notes=report_wiki.Reports({"1":book.source},entries)
    notes.add(page,p)
    a,b=[replies(book,p,i) for i in (1,2)]
    task1,task2=[notes.review(book,p,r) for r in (a,b)]
    graph,rows=notes.view()
    assert len(rows)==1 and not graph.collection(kind="reading_lead")
    assert len(graph.collection(kind="report_review"))==2 and len(graph.collection(kind="wiki_block"))==2
    assert not notes.view(across=True)[1]
    for source in (a["records"][0]["id"],a["output"]["unit"]["id"]):
        after,leads=notes.view(withdrawn=[source])
        assert task1 not in after.nodes and task2 in after.nodes and leads==rows
        assert graph.nodes.keys()-after.nodes.keys()==graph.affected([source])
    for ref in speaker_index.dependencies(p):
        held,remaining=notes.view(withdrawn=[ref])
        assert not remaining and not held.collection(kind="wiki_block") and not held.collection(kind="report_review")
    assert notes.view()[0].nodes==graph.nodes
    with pytest.raises(ValueError):
        notes.review(book,dict(p,proof="other"),b)


def test_wrong_identity_source_order_and_prior_revision_rejected():
    book,page,p,entries=example(1,"w","许原认为资源很重要，必须讨论其来源。")
    with pytest.raises(ValueError):
        report_wiki.Reports({},entries).add(page,p)
    with pytest.raises(ValueError):
        report_wiki.Reports({"1":book.source},dict(entries,b=dict(entries["a"],target="other"))).add(page,p)
    notes=report_wiki.Reports({"1":book.source},entries)
    for field,value in (("identity","other"),("term","b"),("proof","other"),("end",p["end"]-1)):
        with pytest.raises((KeyError,ValueError)):
            notes.add(page,dict(p,**{field:value}))
    swapped=deepcopy(p)
    swapped["frames"][0]["spans"]["proposition"][0]+=1
    with pytest.raises(ValueError):
        notes.add(page,swapped)
    page.document_revision_id="new"
    with pytest.raises(ValueError):
        notes.add(page,p)
    assert not notes.view()[1]

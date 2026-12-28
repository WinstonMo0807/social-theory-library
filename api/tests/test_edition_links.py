from uuid import UUID,uuid5
import pytest

from catalog.services.academic_reading import digest,Page,Volume
from catalog.services.retrieval.edition_links import WorkingLinks
from catalog.services.retrieval.edition_live import rowfields


def prepare():
    kb="09b3c78f-ebf0-43f2-8434-e1756532c2a6"
    src=dict(work="w",edition="ed",asset="a",rev="r",revision="p",access="registered",
             text_hash="t",asset_hash="f",pages=2)
    pages=[Page(i,str(i),"",text,digest(text)) for i,text in enumerate(("甲云　乙","又有丙"),1)]
    book=Volume(src,pages,[])
    h=dict(Work="w",Edition="ed",Asset="a",Revision="r",Publication="p",Access="registered",
           TextHash="t",FileHash="f",Count=3,Document="book")
    doc=str(uuid5(UUID(kb),h["Document"]))
    parts=[("a",1,0,2),("b",1,3,4),("c",2,0,3)]
    anchors={}
    rows=[]
    for i,(anchor,n,x,y) in enumerate(parts):
        content=pages[n-1].text[x:y]
        checksum=digest(content)
        anchors[anchor]=[n,x,y,checksum]
        p=dict(Anchor=anchor,Window=str(i),Ordinal=i,Offset=i*10,Checksum=checksum,
               Segments=[dict(Page=n,Start=x,End=y,Checksum=checksum)])
        row=rowfields(kb,doc,h,dict(Position=p,Fragments=[content],Previous="",Next=""),True)
        rows.append(row)
    stamp=dict(kind="revision_page_whitespace",page_id="1",page_number=1,revision="r",
               page_hash=pages[0].checksum,start=2,end=3,checksum=digest("　"))
    stamp["id"]=digest(stamp)
    spans=[[1,1,4],[2,0,2]]
    role=dict(parts=[["a",1,2],["b",3,4],["c",0,2]],page_sources=[stamp],
              evidence=book.evidence(spans)["id"],spans=spans,segments=["云　乙","又有"])
    note=dict(id="draft",state="machine_draft",review_required=True,edition="ed",focus="x",
              speaker_verified=False,retrieval_eligible=False,publication_eligible=False,
              can_reuse_as_source=False,links={a:"link" for a in anchors},
              sources={"x":dict(roles={"quote":role})})
    allowed=[True]
    def authorize():
        if not allowed[0]:
            raise PermissionError
    return WorkingLinks(book,h,kb,anchors,authorize),rows,note,role,allowed


def test_reverse_navigation_requires_current_access_in_both_directions():
    graph,rows,note,_,allowed=prepare()
    for row in reversed(rows):
        graph.add(row)
    for i in ("draft","another"):
        graph.attach(dict(note,id=i))
        assert graph.neighbors(note=i)==sorted(r["id"] for r in rows)
    assert graph.neighbors(chunk=rows[0]["id"])==["another","draft"]
    allowed[0]=False
    with pytest.raises(PermissionError):
        graph.neighbors(chunk=rows[1]["id"])
    with pytest.raises(PermissionError):
        graph.neighbors(note="another")


@pytest.mark.parametrize("case",["disabled","private","later","wrong_anchor","moved","missing","repeat","hash"])
def test_reject_foreign_changed_and_partial_windows(case):
    graph,rows,note,_,_=prepare()
    r=rows[1]
    if case=="disabled":
        r["is_enabled"]=False
    elif case=="private":
        r["metadata"]["Source"]=dict(r["metadata"]["Source"],Access="public")
    elif case=="later":
        r["content_revision"]=1
    elif case=="wrong_anchor":
        r["source_locators"][0]["source_id"]="other"
    elif case=="moved":
        r["knowledge_id"]="unrelated"
    elif case=="missing":
        rows.pop()
    elif case=="repeat":
        rows.append(r)
    elif case=="hash":
        r["content"]="丙"
    with pytest.raises(ValueError):
        for row in rows:
            graph.add(row)
        graph.attach(note)
    assert not graph.neighbors(note="draft")


@pytest.mark.parametrize("case",["gaps","overlap","source","edition","text","role","citation","status"])
def test_never_infer_missing_context_or_promote_machine_work(case):
    graph,rows,note,role,_=prepare()
    for row in rows:
        graph.add(row)
    if case=="gaps":
        role["page_sources"]=[]
    elif case=="overlap":
        role["parts"].append(role["parts"][0])
    elif case=="source":
        role["page_sources"][0]["revision"]="other"
    elif case=="edition":
        note["edition"]="translation"
    elif case=="text":
        role["segments"][1]="释义"
    elif case=="role":
        role["evidence"]="editor"
    elif case=="citation":
        note["links"].pop("a")
    elif case=="status":
        note["retrieval_eligible"]=True
    with pytest.raises(ValueError):
        graph.attach(note)
    assert not any(graph.neighbors(chunk=r["id"]) for r in rows)

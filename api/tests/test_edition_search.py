from types import SimpleNamespace
from uuid import UUID,uuid5
import pytest

from catalog.services.retrieval import edition_search as service
from catalog.services.retrieval.edition_live import rowkey

KB="7c01a392-8113-455f-abc1-d5ef205e2ec8"
OTHER="ee129128-5155-4251-ad26-be37c90202b1"


def book(ed,level):
    src=dict(edition=ed,access=level,work="w",rev="r",asset="a",revision="publication",scope="s"+ed)
    info=dict(source=src,expected=5,model="e5",generation="gen",document="book"+ed,text_hash="hash")
    return dict(complete=True,kb=KB if level=="public" else OTHER,info=info,access=level,file_hash="file")


def shelf():
    return {k:book(k,"registered" if k=="third" else "public") for k in ("first","second","third")}


def live(user,keys):
    return ("actor" if user else None,["public","registered"] if user else ["public"],
            [shelf()[k]["info"]["source"] for k in keys])


def test_one_request_with_exact_edition_and_kb_constraints(monkeypatch):
    monkeypatch.setattr(service,"live_scope",live)
    _,_,bindings=service.plan(True,["first","third"],shelf())
    _,payload=service.request_body(bindings,"原话","keyword",20,None)
    assert payload["knowledge_base_ids"]==sorted([KB,OTHER])
    assert len(payload["knowledge_ids"])==2
    assert str(uuid5(UUID(KB),"booksecond")) not in payload["knowledge_ids"]
    assert payload["skip_context_enrichment"] and payload["disable_vector_match"]
    with pytest.raises(ValueError):
        service.plan(False,["first","third"],shelf())
    with pytest.raises(ValueError):
        service.plan(True,[],shelf())


@pytest.mark.parametrize("issue",["anonymous","stale","model","generation","missing","unknown","repeated","unready"])
def test_scope_failure_precedes_engine_call(issue,monkeypatch):
    from catalog.services.retrieval import weknora
    generation=SimpleNamespace(pk="gen",config_snapshot={"embedding_artifact":"e5"})
    monkeypatch.setattr(weknora,"active_generation",lambda:generation)
    monkeypatch.setattr(service,"live_scope",live)
    books=shelf()
    requested=["first","third"]
    if issue=="stale":
        books["first"]["info"]["source"]["revision"]="retired"
    elif issue in ("model","generation"):
        books["first"]["info"][issue]="other"
    elif issue=="missing":
        books.pop("first")
    elif issue=="unknown":
        requested.append("missing")
    elif issue=="repeated":
        requested*=2
    elif issue=="unready":
        books["first"]["complete"]=False
    called=[]
    with pytest.raises(ValueError):
        service.search(lambda *a,**kw:called.append(a),issue!="anonymous",requested,books,
                       generation,"问题",lambda:None,mode="keyword")
    assert not called


def test_post_check_and_unexpected_cross_book_results(monkeypatch):
    from catalog.services.retrieval import weknora
    generation=SimpleNamespace(pk="gen",config_snapshot={"embedding_artifact":"e5"})
    monkeypatch.setattr(weknora,"active_generation",lambda:generation)
    monkeypatch.setattr(service,"live_scope",live)
    books=shelf()
    def send(*args,**kwargs):
        return dict(success=True,data=[{"knowledge_id":str(uuid5(UUID(KB),"booksecond"))}])
    with pytest.raises(ValueError):
        service.search(send,True,["first"],books,generation,"问题",lambda:None,mode="keyword")
    def withdraw(*args,**kwargs):
        books["first"]["complete"]=False
        return dict(success=True,data=[])
    with pytest.raises(ValueError):
        service.search(withdraw,True,["first"],books,generation,"问题",lambda:None,mode="keyword")


def test_checked_native_match_cannot_be_an_adjacent_segment():
    entry=book("first","public")
    doc=str(uuid5(UUID(KB),"bookfirst"))
    src=dict(Document="bookfirst",Work="w",Edition="first",Asset="a",Revision="r",Publication="publication",
             Access="public",TextHash="hash",FileHash="file",Model="e5",Count=5)
    proof=dict(Anchor="proof",Window="key",Ordinal=1,Offset=4,Checksum="c",
               Segments=[dict(Page=1,Start=2,End=4,Checksum="c")])
    hit=dict(knowledge_id=doc,knowledge_base_id=KB,id=rowkey(doc,"key"),chunk_index=1,start_at=4,end_at=6,
             content="原文",chunk_type="text",match_type=0,score=.8,chunk_metadata=dict(Source=src,Evidence=proof),
             source_locators=[dict(type="pdf",mapping="exact",source_id="proof",source_hash="file",page=1,quote="原文")])
    assert service.check_candidate(hit,entry)==dict(id="key",source_revision="publication")
    for field,bad in (("knowledge_base_id",OTHER),("match_type",2),("start_at",3),("id","other"),("content","改字")):
        with pytest.raises(ValueError):
            service.check_candidate(dict(hit,**{field:bad}),entry)

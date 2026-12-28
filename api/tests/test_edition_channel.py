"""The authorized edition path and the common STL ranking chain, with no external IO."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid4, uuid5

import httpx
import pytest

from catalog.services import discovery_projection as dp, discovery_sessions
from catalog.services.knowledge_sources import digest
from catalog.services.retrieval import edition_bundle, weknora
from catalog.services.retrieval.academic_exact import live_scope
from catalog.services.retrieval.edition_channel import EditionChannel
from catalog.services.retrieval.edition_live import rowkey
from ingestion.models import ProcessingJob
from tests.test_weknora_standard import book


@pytest.fixture
def data(book, settings, monkeypatch):
    ed,asset,docs,g,scopes = book
    g.dimensions = 384
    g.save(update_fields=["dimensions"])
    settings.MAC_INTELLIGENCE_ENABLED = False
    settings.MAC_KNOWLEDGE_AUXILIARY_ENABLED = False
    def offline(*args,**kwargs):
        pytest.fail("unexpected external or fallback request")
    monkeypatch.setattr(dp,"meili",offline)
    monkeypatch.setattr(httpx.HTTPTransport,"handle_request",offline)
    status = weknora.DiscoverySourceState.objects.get(generation=g,source_id=ed.pk)
    key = str(ed.pk)
    item, = live_scope(None,[key])[2]
    job = ProcessingJob.objects.create(job_type="discovery_index",status="succeeded",
        stats=dict(source_type="edition",source_id=key,source_revision=item["revision"],
                   action="source",generation_id=str(g.pk),projection_version=2,
                   structure_id=str(uuid4()),documents=len(docs)))
    status.job = job
    status.save(update_fields=["job"])
    info = edition_bundle.header(dict(item,kw=len(docs),vec=len(docs)),status,job,g)
    kb = str(uuid4())
    native = str(uuid5(UUID(kb),info["document"]))
    shelf = {key:dict(info=info,kb=kb,access="public",file_hash=asset.sha256,complete=True)}
    src = dict(Document=info["document"],Work=item["work"],Edition=key,Asset=item["asset"],
               Revision=item["rev"],Publication=item["revision"],Access=item["access"],
               TextHash=info["text_hash"],FileHash=asset.sha256,Model=info["model"],Count=len(docs))
    originals = weknora.approved(g,scopes,["public"],{})
    hits = []
    from catalog.models import RevisionPage
    for i,d in enumerate(docs):
        source,text = originals[str(d.pk)]
        page = RevisionPage.objects.get(document_revision=d.document_revision,page_number=i+1)
        p = dict(Window=str(d.pk),Anchor=source.anchor,Ordinal=i,Offset=10,Checksum=digest(text),
                 InputHash=d.input_hash,Segments=[dict(Page=i+1,Start=0,End=len(text),Checksum=digest(text),
                    Label=page.printed_label,PageID=str(page.pk),PageHash=page.content_hash)])
        hits.append(dict(knowledge_id=native,knowledge_base_id=kb,id=rowkey(native,str(d.pk)),
            chunk_index=i,start_at=10,end_at=10+len(text),content=text,chunk_type="text",
            match_type=0,score=.87,chunk_metadata=dict(Source=src,Evidence=p),
            source_locators=[dict(type="pdf",mapping="exact",source_id=source.anchor,
                source_hash=asset.sha256,page=i+1,quote=text)]))
    log = []
    def send(method,path,json):
        assert method=="POST" and path==f"knowledge-bases/{kb}/hybrid-search"
        assert json["knowledge_ids"]==[native] and json["knowledge_base_ids"]==[kb]
        assert json["skip_context_enrichment"] is True
        mode = "vector" if json["disable_keywords_match"] else "keyword"
        assert json["disable_vector_match"]==(mode=="keyword")
        assert ("query_embedding" in json)==(mode=="vector")
        log.append(mode)
        return dict(success=True,data=[hits[int(mode=="vector")]])
    def embed(texts,**kwargs):
        log.append("encode")
        return {"vectors":[[.1]*384]}
    def score(query,rows,size,model,**kw):
        log.append("rank")
        return rows,[]
    monkeypatch.setattr(weknora,"embed_texts",embed)
    monkeypatch.setattr(discovery_sessions,"_rerank",score)
    def route(user=None,request=send,authorize=lambda:None):
        return EditionChannel(user,[key],shelf,g,request,authorize)
    return SimpleNamespace(route=route, state=status,g=g,hits=hits,shelf=shelf,ed=ed,asset=asset,
                           key=key,log=log,send=send,docs=docs)


@pytest.mark.parametrize("keyword_only",[False,True])
def test_reuses_public_pipeline_with_a_single_fusion_and_exact_anchors(data,keyword_only):
    channel = data.route()
    reply = channel.retrieve("理论的适用条件",keyword_only=keyword_only)
    assert not reply["warnings"],reply["warnings"]
    assert data.log==(["keyword"] if keyword_only else ["keyword","encode","vector","rank"])
    assert reply["index_uid"].startswith("weknora:editions:")
    assert reply["coverage"]["eligible_editions"]==1 and reply["coverage"]["passage_count"]==2
    assert {row["id"] for row in reply["rows"]}=={str(d.pk) for d in data.docs[:1 if keyword_only else 2]}
    assert all(r["locator"]["exact"]==r["text"] for r in reply["rows"])
    assert all(r["attribution"]["status"]=="unknown" for r in reply["rows"])
    with pytest.raises(ValueError):
        channel.retrieve("another")


@pytest.mark.parametrize("fault",["checksum","metadata","version","identity","connection","duplicate",
                                  "foreign","locator","actor","job","missing","after_ranking",
                                  "page_hash","page_id","print","input","rebind","anchor_after","bad_page_format"])
def test_no_partial_results_or_fallback_after_drift(data,reader_user,fault,monkeypatch):
    def send(*a,**kw):
        result = deepcopy(data.send(*a,**kw))
        hit = result["data"][0]
        if fault=="checksum":
            hit["content"] = hit["content"][::-1]
        if fault=="metadata":
            hit["chunk_metadata"]["Source"]["Revision"] = "other"
        if fault=="version":
            type(data.ed).objects.filter(pk=data.ed.pk).update(active_catalog_revision=None)
        if fault=="identity":
            type(data.asset).objects.filter(pk=data.asset.pk).update(sha256="a"*64)
        if fault=="connection":
            raise httpx.ConnectError("no private message in response")
        if fault=="duplicate":
            result["data"] = [hit,hit]
        if fault=="foreign":
            hit["knowledge_id"] = str(uuid4())
        if fault=="locator":
            hit["source_locators"][0]["page"] += 1
        segment = hit["chunk_metadata"]["Evidence"]["Segments"][0]
        if fault=="page_hash":
            segment["PageHash"] = "f"*64
        if fault=="page_id":
            segment["PageID"] = str(uuid4())
        if fault=="bad_page_format":
            segment["PageID"] = "wrong-format"
        if fault=="print":
            segment["Label"] = "unverified"
        if fault=="input":
            hit["chunk_metadata"]["Evidence"]["InputHash"] = "a"*64
        if fault=="rebind":
            channel.shelf[data.key]["kb"] = str(uuid4())
        if fault=="actor":
            type(reader_user).objects.filter(pk=reader_user.pk).update(is_active=False)
        return result
    if fault=="job":
        ProcessingJob.objects.filter(pk=data.state.job_id).update(status="failed")
    if fault=="missing":
        data.shelf[data.key]["complete"]=False
    if fault=="anchor_after":
        from catalog.models import KnowledgeLegacyMapping
        def invalidate(q,rows,*a,**kw):
            data.log.append("rank")
            KnowledgeLegacyMapping.objects.filter(source_type="discovery_document",
                source_id=data.docs[0].pk).update(quality="invalidated")
            return rows,[]
        monkeypatch.setattr(discovery_sessions,"_rerank",invalidate)
    if fault=="after_ranking":
        def withdraw(q,rows,*a,**kw):
            data.log.append("rank")
            type(reader_user).objects.filter(pk=reader_user.pk).update(is_active=False)
            return rows,[]
        monkeypatch.setattr(discovery_sessions,"_rerank",withdraw)
    channel = data.route(reader_user,send)
    result = channel.retrieve("论断的依据")
    assert result["rows"]==[] and result["coverage"]["partial"] is True
    assert result["warnings"][0]["code"] in ("edition_provider_unavailable","provider_scope_changed")
    assert "private message" not in str(result)
    assert data.log==([] if fault in ("missing","job") else ["keyword","encode","vector","rank"]
                      if fault in ("after_ranking","anchor_after") else ["keyword"])


def test_halt_is_not_converted_to_a_provider_error(data):
    def halt():
        raise InterruptedError("operator")
    with pytest.raises(InterruptedError):
        data.route(authorize=halt).retrieve("理论")
    assert not data.log


def test_empty_and_wrong_edition_are_never_interpreted_as_all(data):
    from catalog.services.retrieval.coverage import sql_coverage
    for keys in ([],[str(uuid4())]):
        filters = {"_edition_ids":keys}
        assert dp.current_scopes("passages",["public"],filters)==[]
        assert not dp.validate_discovery_results("passages",[dict(id=str(d.pk),source_revision=d.source_revision)
                    for d in data.docs],["public"],filters=filters)
        assert not dp.discovery_coverage(["public"],filters)["eligible_editions"]
        assert not sql_coverage(["public"],filters,data.g)["eligible_editions"]
    for selected in ([],[data.key,data.key],[str(uuid4())],[data.key,str(uuid4())]):
        with pytest.raises(ValueError):
            EditionChannel(None,selected,data.shelf,data.g,data.send,lambda:None)
    assert not data.log

"""Bind a single technical document per edition, with receipts for every window. Read only."""
from collections import Counter
from pathlib import Path
import time

from d2_discourse_plan import guarded
from d2_unseen import BASE,SHA,key,sha,shelf,valid
from d2_prefix import safe


def snapshot(g,item):
    from catalog.models import DiscoverySourceState
    from catalog.services.retrieval.edition_bundle import header
    state=DiscoverySourceState.objects.select_related("job","catalog_revision__edition").get(
        generation=g,source_type="edition",source_id=item["edition"])
    valid(state.catalog_revision.edition.active_catalog_revision_id==state.catalog_revision_id and
          str(state.catalog_revision.document_revision_id)==item["rev"] and
          str(state.catalog_revision.reader_asset_id)==item["asset"],"publication")
    return header(item,state,state.job,g)


def provenance(g,item):
    from ingestion.models import ProcessingJob
    history=ProcessingJob.objects.filter(job_type="discovery_index",stats__generation_id=str(g.pk),
        stats__source_id=item["edition"]).order_by("created_at","pk")
    return [dict(id=str(j.pk),same_revision=j.stats.get("source_revision")==item["revision"],
                 status=j.status,error=j.error_code,structure=j.stats.get("structure_id"),
                 since=j.created_at.isoformat(),updated=j.updated_at.isoformat()) for j in history]


def rows(g,item,book,info,check,selected=None):
    from catalog.models import DiscoveryDocument, KnowledgeLegacyMapping, EvidenceSegment
    from catalog.services.discovery_indexing import _chunk_id
    from catalog.services.discovery_sources import fingerprint
    from catalog.services.academic_reading import digest
    from catalog.services.retrieval.edition_bundle import role
    from django.db.models import F

    docs=DiscoveryDocument.objects.filter(generation=g,channel="passages",source_type="edition",
        source_id=item["edition"],edition_id=item["edition"],source_revision=item["revision"],
        document_revision_id=item["rev"],scope_token=item["scope"],access_status=item["access"])
    if selected is not None:
        docs=docs.filter(pk__in=[r[0] for r in selected])
    keys=("unit_id","structure_id","context_version","projection_layout","source_start_offset","pdf_page",
          "evidence_span_id","snapshot_id","node_segment_ids")
    query=docs.order_by("pk").values("pk","keyword_ready","vector_ready","indexed_at","text",
        "start_offset","end_offset","input_hash","created_at",
        **{k:F("payload__"+k) for k in keys})
    records=[]
    older=[]
    source={"source_type":"edition","source_id":item["edition"],"source_revision":item["revision"]}
    stream=query.iterator(chunk_size=128)
    from itertools import islice
    while True:
        check()
        batch=list(islice(stream,128))
        if not batch:
            break
        links={str(k):v for k,v in KnowledgeLegacyMapping.objects.filter(
            source_type="discovery_document",source_id__in=[r["pk"] for r in batch],
            target_type="anchor",quality="verified_text").values_list("source_id","target_id")}
        positions={}
        for relation in EvidenceSegment.objects.filter(anchor_id__in=links.values()).values_list(
                "anchor_id","page_id","start","end","content_hash","anchor__content_hash",
                "anchor__validation","anchor__document_revision_id","order"):
            valid(relation[0] not in positions,"multi-segment needs its own adapter")
            positions[relation[0]]=relation
        for row in batch:
            current=role(row["keyword_ready"],row["vector_ready"],row["projection_layout"],row["structure_id"],
                         row["context_version"],row["evidence_span_id"],info["structure"])=="current"
            unit=row["unit_id"]
            valid(row["pk"]==_chunk_id(g,source,unit,row["start_offset"],row["end_offset"],
                  ":context-1" if current else ""),"different projection id")
            uid=str(row["pk"])
            n=row["pdf_page"]
            start=row["source_start_offset"]+row["start_offset"]
            end=row["source_start_offset"]+row["end_offset"]
            body=row["text"]
            valid(1<=n<=len(book.pages) and book.pages[n-1].text[start:end]==body,"different text")
            cid=digest(body)
            if not current:
                valid(uid not in links and unit==row["evidence_span_id"],"unclassified")
                older.append(dict(id=uid,span=unit,position=[n,start,end],checksum=cid,
                                  created=row["created_at"].isoformat(),indexed=row["indexed_at"] is not None))
                continue
            anchor=links[uid]
            v=positions[anchor]
            valid(row["indexed_at"] and unit=="window-v2:"+fingerprint(row["node_segment_ids"])
                  and str(v[1])==row["snapshot_id"]==book.pages[n-1].key
                  and v[2:7]==(start,end,cid,digest([body]),"verified_text") and
                  str(v[7])==item["rev"] and v[8]==0,"unmatched locator")
            records.append([uid,n,start,end,str(anchor),cid,row["input_hash"]])
    if selected is not None:
        found={r[0]:r for r in records}
        valid(not older and len(records)==len(found)==len(selected),"readback count")
        return [found[r[0]] for r in selected]
    valid(len(records)+len(older)==item["n"],"unexpected counts")
    return records,older


def run(check,store):
    from readonly import g
    from catalog.services.academic_reading import authorized_volume,digest
    from catalog.services.retrieval import edition_bundle as eb
    from catalog.services.retrieval.compiled_evidence import identity
    items,statuses,current=shelf(check)
    code=[sha(Path(m)) for m in (__file__,eb.__file__)]
    stats=Counter()
    docs={}
    jobs=Counter()
    unique=set()
    started=time.monotonic()
    for i,item in enumerate(items):
        if i and i%4==0:
            time.sleep(.4)
        current()
        ed=item["edition"]
        info=snapshot(g,item)
        book=authorized_volume(item,statuses,check,raw_only=True)
        job=digest(["logical-edition-plan-1",SHA,code,info,book.snapshot])
        def compile_plan():
            entries,old=rows(g,item,book,info,check)
            plan=eb.assemble(info,book,entries,old,check)
            if old:
                plan["history"]=provenance(g,item)
            return plan
        def live():
            current()
            valid(info==snapshot(g,item),"changed")
        plan=store.step("edition-plan",job,compile_plan,live)
        valid(plan["info"]==info and plan["upload_authorized"] is False,"plan changed")
        for h in plan.get("history",[]):
            jobs[(h["status"],h["error"],h["same_revision"],h["id"]==info["job"])]+=1
        if plan["source_complete"]:
            def fresh():
                current()
                return snapshot(g,item)
            def verify(selected):
                return rows(g,item,book,info,check,selected)
            for index in sorted({0,len(plan["groups"])-1}):
                _,bound=eb.read_batch(plan,fresh,lambda s:s["access"] in statuses and s["edition"]==ed,
                                      index,verify,check)
                stats["rebound"]+=len(bound)
        stats.update(plan["counts"])
        stats["accepted_locally"]+=plan["source_complete"]
        stats["editions"]+=1
        stats["bytes"]+=(BASE/"artifacts"/(job+".json")).stat().st_size
        unique.add(info["document"])
        docs[ed]=dict(key=job,body=identity(plan),document=info["document"],count=info["expected"])
        live()
        if (i+1)%8==0:
            print("edition",i+1,stats["current"],stats["legacy"],flush=True)
    current()
    valid(len(unique)==len(docs)==58 and stats["current"]==150562 and stats["legacy"]==11,"drift")
    manifest=dict(books=docs,scope=SHA,counts=dict(stats),code=code,state="local_plan",model_calls=0,
                  upload_authorized=False)
    store.put(digest(manifest),manifest)
    print("plan",digest(manifest),dict(stats),jobs,round(time.monotonic()-started,2),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("edition-plan",run))

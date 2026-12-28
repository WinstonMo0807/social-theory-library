"""Read-only transport controls for the isolated edition channel. No model or question grading."""
from collections import Counter
from math import isfinite
from pathlib import Path
import os
import time
from unittest.mock import patch

from contexts import preflight, session
from d2_discourse_plan import key
from d2_unseen import sha
from maintenance.edition_controls import require, selection_cases

CONTROL = "e9425924fb3362f30988f4bef7a719fd7cf8a2cb2e2709e12279afd8314f144c"
VERSION = "edition-service-1"


def receipt(store, modules):
    proof = store.get(CONTROL)
    require(proof and key(proof)==CONTROL and proof["transport"]=="reconstructed" and
            proof["windows"]==150562 and proof["requests"]==62 and proof["model_calls"]==0 and
            proof["counts"]==dict(single=58,pair=1,editions=1,anonymous=1,full=1,denied=3,hydrated=131) and
            proof["code"]==[sha(Path(m.__file__)) for m in modules],"missing_control")


def instrument(request, books, documents, selected, query, guard, observation):
    """One native lexical search, only for the server-selected editions."""
    kbs = sorted({books[ed]["kb"] for ed in selected})
    allowed = {documents[ed]:books[ed]["kb"] for ed in selected}
    require(len(allowed)==len(selected),"ambiguous_document")
    def send(method,path,json):
        guard()
        require(not observation and method=="POST" and path==f"knowledge-bases/{kbs[0]}/hybrid-search"
                and json==dict(query_text=query,knowledge_base_ids=kbs,knowledge_ids=sorted(allowed),
                    skip_context_enrichment=True,disable_keywords_match=False,
                    disable_vector_match=True,match_count=20)
                and json["skip_context_enrichment"] is True and json["disable_keywords_match"] is False
                and json["disable_vector_match"] is True and type(json["match_count"]) is int,"different_request")
        begin=time.monotonic()
        reply=request(path,json=json).raise_for_status().json()
        ms=round((time.monotonic()-begin)*1000,2)
        guard()
        hits=reply["data"] if reply["data"] is not None else []
        require(reply["success"] is True and isinstance(hits,list) and len(hits)<=20 and
                all(h["knowledge_id"] in allowed and allowed[h["knowledge_id"]]==h["knowledge_base_id"]
                    for h in hits),"wrong_document")
        observation.update(ms=ms,
                           ids=[h["chunk_metadata"]["Evidence"]["Window"] for h in hits])
        return reply
    return send


def verify_rows(rows, selected, raw):
    returned=[r["id"] for r in rows]
    require(len(set(raw))==len(raw) and returned==raw and
            all(str(r["edition_id"]) in selected and r["locator"]["exact"]==r["text"]
                and r["locator"]["reader_url"] for r in rows),"unverified_or_reordered")
    return returned


def case(store, run, number, signature, group, execute, guard):
    """Save only validated aggregate counts. Resume only with the identical scope and program."""
    guard()
    stamp=key([VERSION,run,number,signature])
    def verify(row):
        require(isinstance(row,dict) and set(row)=={"case","group","raw","returned","calls","models",
                "initial_hit","final_hit","ms","http_ms"} and row["case"]==stamp and row["group"]==group
                and all(type(row[k]) is int for k in ("raw","returned","calls","models"))
                and 0<=row["returned"]==row["raw"]<=20 and row["calls"]==1 and row["models"]==0
                and type(row["initial_hit"]) is bool and row["initial_hit"] is row["final_hit"]
                and (not row["initial_hit"] or row["raw"]>0)
                and all(type(row[k]) in (int,float) and isfinite(row[k]) for k in ("ms","http_ms"))
                and 0<=row["http_ms"]<=row["ms"],"incomplete_case")
    row=store.get(stamp)
    if row is None:
        row=dict(execute(),case=stamp)
        verify(row)
        guard()
        store.put(stamp,row)
        require(store.get(stamp)==row,"unconfirmed_receipt")
    else:
        verify(row)
    guard()
    return row


def run(check,store):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services import discovery_projection
    from catalog.services.retrieval import edition_channel, edition_search, search, coverage
    from catalog.discovery_index_models import DiscoveryDocument
    from readonly import g
    from maintenance import edition_controls
    from d2_bound_service import active, Pilot, ROOT, FOLDER, read, desk
    from d2_shelf_scope import confinement, meter
    from d2_shelf_checks import load
    from d2_voice_cycle import resident
    from resource_cycle import inactive
    from books.shelf_session import scheduled_pause

    modules = (edition_controls,edition_channel,edition_search,search,coverage,discovery_projection)
    receipt(store,modules)
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        require(cursor.fetchone()==("on",),"not_readonly")
    desk.verify_directory(FOLDER)
    confinement()
    folder=FOLDER/("edition-channel-"+str(time.time_ns()))
    folder.mkdir(mode=0o700)
    print(folder.name,flush=True)
    def guard():
        check()
        if scheduled_pause() or not preflight.continuity():
            raise InterruptedError("continuity")
    usage=ROOT/"usage.jsonl"
    size=usage.stat().st_size
    def unused():
        guard()
        require(usage.stat().st_size==size,"unexpected_usage")
    entries=[]
    # A second check immediately before startup includes the outer guard's swap budget.
    preflight.reserve(session.Probe(),scheduled_pause,preflight.continuity,
                      lambda watch:inactive() and not resident(watch),heavy=True,watch=check)
    with active(folder,guard,None,None) as sample:
        from deploy import new
        config=read(ROOT/"kb.json")
        initial=read(ROOT/"phase3-20261224/receipt.json")
        require(initial["kb"]==config["kb"],"wrong_workspace")
        client=Pilot(config,initial["bindings"],guard)
        try:
            client.login(ROOT/"admin.json",config)
            before=meter(client)
            books,ids,controls,refresh,isolation=load(client,config,store)
            user=get_user_model().objects.get(username="stl-test-reader",is_active=True)
            run_id=key([VERSION,CONTROL,sha(Path(__file__)),new,books,ids,str(user.pk)])
            def ready():
                unused()
                refresh()
                isolation()
                require(sample("read_only"),"unready")
            def forbidden(*args,**kwargs):
                raise AssertionError("unplanned_inference_or_fallback")
            for number,(label,selected,signed) in enumerate(selection_cases(books),1):
                if (number-1)%4==0 or label!="single":
                    ready()
                # A known short fragment from an authorized indexed window is a location
                # control only. Never emit the fragment, document id or target in the log.
                principal=user if signed else None
                guard()
                edition_search.plan(principal,selected,books)
                anchor=controls[selected[0]][0]
                text=DiscoveryDocument.objects.values_list("text",flat=True).get(
                    generation=g,source_id=selected[0],pk=anchor,keyword_ready=True,channel="passages")
                query=" ".join(text.split()).strip(' "“”')[:40].strip()
                require(query and not edition_channel.weknora._explicit_quote(query),"bad_control")
                def execute():
                    evidence={}
                    request=instrument(client.session.post,books,ids,selected,query,guard,evidence)
                    provider=edition_channel.EditionChannel(principal,selected,books,g,request,guard)
                    begin=time.monotonic()
                    with patch.object(discovery_projection,"meili",forbidden), \
                            patch.object(edition_channel.weknora,"embed_texts",forbidden), \
                            patch("catalog.services.discovery_sessions._rerank",forbidden):
                        result=provider.retrieve(query,keyword_only=True,limit=20)
                    elapsed=round((time.monotonic()-begin)*1000,2)
                    require(not result["warnings"] and provider.calls==["keyword"]
                            and not result["coverage"]["partial"]
                            and result["coverage"]["eligible_editions"]==len(selected)
                            and result["retrieval"]["inference"]["calls"]==0,"different_route")
                    rows=result["rows"]
                    raw=evidence["ids"]
                    returned=verify_rows(rows,selected,raw)
                    unused()
                    return dict(group=label,raw=len(raw),returned=len(rows),calls=1,models=0,
                                initial_hit=anchor in raw, final_hit=anchor in returned,
                                ms=elapsed,http_ms=evidence["ms"])
                entries.append(case(store,run_id,number,key([label,selected,anchor,query]),label,execute,guard))
                if number%4==0 or label!="single":
                    print("checked",number,label,flush=True)
                time.sleep(.24)
            ready()
            require(meter(client)==before and len(entries)==62,"unexpected_activity")
        finally:
            client.close()
    unused()
    receipt(store,modules)
    require(inactive(),"service_still_running")
    counts=Counter(row["group"] for row in entries)
    report=dict(transport="isolated-standard",run=run_id,control=CONTROL,groups=dict(counts),
                rows=entries,production=False,grades=None,model_calls=0)
    stamp=key(report)
    store.put(stamp,report)
    require(store.get(stamp)==report,"missing_summary")
    print("edition-live",stamp,len(entries),sum(r["initial_hit"] for r in entries),
          sum(r["final_hit"] for r in entries),flush=True)


if __name__=="__main__":
    from scholar.edition_trial import StrictProbe
    os.umask(0o077)
    preflight.main(True)
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("edition-live",False,run))

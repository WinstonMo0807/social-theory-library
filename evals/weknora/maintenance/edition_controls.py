"""Read-only survey of the STL serving path over the 58 registered editions.

Known controls are rebuilt from the sealed window ledger and revision pages.
Transport is substituted at the HTTP boundary. No inference, actual Standard
search, relevance labels, reader queries or update of prior blind studies.
"""
from collections import Counter, defaultdict
from math import ceil
from pathlib import Path
from statistics import median
from time import monotonic, sleep
from unittest.mock import patch

from contexts import session
from d2_discourse_plan import safe
from d2_work import shelf


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def replay_row(entry, plan, native):
    from catalog.models import RevisionPage
    from catalog.services.knowledge_sources import digest
    from catalog.services.retrieval.edition_live import rowfields
    from django.db.models.functions import Length
    info = entry["info"]
    s = info["source"]
    keys = plan["groups"][0]["rows"]
    wid,n,a,b,anchor,checksum,model_input = keys[0]
    pages = RevisionPage.objects.filter(document_revision_id=s["rev"])
    page = pages.only("text","content_hash","printed_label").get(page_number=n)
    prior = list(pages.filter(page_number__lt=n).values_list(Length("text"),flat=True))
    text = page.text[a:b]
    require(len(prior)==n-1 and 0<=a<b<=len(page.text) and digest(text)==checksum
            and digest(page.text)==page.content_hash, "different_page")
    pos = dict(Window=wid,Anchor=anchor,Ordinal=0,Checksum=checksum,InputHash=model_input,
               Offset=sum(prior)+len(prior)+a,Segments=[dict(Page=n,Label=page.printed_label,
               PageID=str(page.pk),PageHash=page.content_hash,Start=a,End=b,Checksum=checksum)])
    src = dict(Document=info["document"],Work=s["work"],Edition=s["edition"],Asset=s["asset"],
               Revision=s["rev"],Publication=s["revision"],Access=s["access"],TextHash=info["text_hash"],
               FileHash=entry["file_hash"],Model=info["model"],Count=info["expected"])
    unit = dict(Position=pos,Fragments=[text],Previous="",Next=keys[1][0] if len(keys)>1 else "")
    row = rowfields(entry["kb"],native,src,unit,True)
    row.update(chunk_metadata=row.pop("metadata"),match_type=0,score=1.)
    return row


def fixtures(check,store,generation):
    from catalog.models import Asset
    from catalog.services.retrieval.compiled_evidence import identity
    from catalog.services.retrieval import edition_bundle
    from d2_shelf_checks import bp, online, PIN, FOLDER, sha, read
    items,_,refresh = shelf(check)
    pilot = FOLDER/"public-packets.json"
    require(not pilot.is_symlink() and sha(pilot)==PIN,"pilot_receipt")
    approvals = [dict(read(pilot),access="public"),*online.checked()]
    by_document = {a["document"]:a for a in approvals}
    docs = store.get(bp.MANIFEST)
    require(len(by_document)==len(items)==58 and identity(docs)==bp.MANIFEST
            and docs["scope"]==bp.SHA and docs["code"]==[sha(Path(p)) for p in
                (bp.plans.__file__,edition_bundle.__file__)],"edition_registry")
    books,rows = {},{}
    for number,item in enumerate(items,1):
        check()
        ed = item["edition"]
        ptr = docs["books"][ed]
        plan = store.get(ptr["key"])
        info = plan["info"]
        require(identity(plan)==ptr["body"] and plan["source_complete"] and
                bp.plans.snapshot(generation,item)==info,"receipt_mismatch")
        a = by_document.pop(info["document"])
        require(a["access"]==item["access"] and a["count"]==info["expected"],"different_publication")
        if a is not approvals[0]:
            proof = online.DONE/(a["document"]+".json")
            require(proof.is_file() and not proof.is_symlink(),"missing_import")
            receipt = read(proof)
            require(receipt["document"]==online.document(a) and receipt["source"]==online.PACKETS
                    and receipt["count"]==a["count"],"different_import")
        file_hash = Asset.objects.values_list("sha256",flat=True).get(pk=item["asset"])
        entry = dict(info=info,kb=a["binding"]["kb"],access=item["access"],complete=True,file_hash=file_hash)
        books[ed] = entry
        rows[ed] = replay_row(entry,plan,online.document(a))
        if number%4==0:
            refresh()
        del plan
    refresh()
    require(not by_document and sum(e["info"]["expected"] for e in books.values())==150562
            and len({r["knowledge_id"] for r in rows.values()})==58, "different_size")
    return books,rows,refresh


def selection_cases(books):
    public = [k for k,entry in books.items() if entry["access"]=="public"]
    login = [k for k,entry in books.items() if entry["access"]=="registered"]
    pairs = defaultdict(list)
    for ed,entry in books.items():
        pairs[entry["info"]["source"]["work"]].append(ed)
    versions, = [v for v in pairs.values() if len(v)>1]
    require((len(public),len(login),len(pairs),len(versions))==(11,47,57,2),"unexpected_shelf")
    for ed in books:
        yield "single",[ed],ed in login
    yield "pair",[public[0],login[0]],True
    yield "editions",versions,True
    yield "anonymous",public,False
    yield "full",list(books),True


def exercise(check,store):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.retrieval.edition_channel import EditionChannel
    from catalog.services.retrieval import edition_channel, edition_search, search, coverage
    from catalog.services import discovery_projection
    from d2_unseen import sha,key
    from readonly import g
    modules = (edition_channel,edition_search,search,coverage,discovery_projection)
    def signature():
        return [sha(Path(p)) for p in [__file__,*(m.__file__ for m in modules)]]
    program = signature()
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        require(cur.fetchone()==("on",),"readonly")
    books,rows,refresh = fixtures(check,store,g)
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    counts = Counter()
    times = []
    sql = []
    timings = {}
    def count_query(execute,statement,params,many,context):
        sql[-1] += 1
        return execute(statement,params,many,context)
    def forbidden(*args,**kwargs):
        raise AssertionError("unexpected_transport")
    with patch.object(discovery_projection,"meili",forbidden), \
            patch.object(edition_channel.weknora,"embed_texts",forbidden), \
            patch("catalog.services.discovery_sessions._rerank",forbidden):
        for label,selected,signed in selection_cases(books):
            check()
            def send(method,path,json):
                check()
                kbs = sorted({books[ed]["kb"] for ed in selected})
                require(method=="POST" and path=="knowledge-bases/"+kbs[0]+"/hybrid-search"
                        and json["knowledge_base_ids"]==kbs and json["knowledge_ids"]==
                        sorted(rows[ed]["knowledge_id"] for ed in selected)
                        and json["disable_vector_match"] and not json["disable_keywords_match"]
                        and json["skip_context_enrichment"],"wrong_scope_before_recall")
                return dict(success=True,data=[rows[ed] for ed in selected])
            route = EditionChannel(user if signed else None,selected,books,g,send,check)
            start = monotonic()
            sql.append(0)
            with connection.execute_wrapper(count_query):
                result = route.retrieve("版次与原文定位检查",keyword_only=True,limit=120)
            times.append(round(1000*(monotonic()-start),2))
            if label!="single":
                timings[label] = dict(ms=times[-1],queries=sql[-1])
            check()
            require(not result["warnings"] and route.calls==["keyword"],"unexpected_channel_state")
            coverage_row = result["coverage"]
            require(coverage_row["eligible_editions"]==len(selected) and
                    coverage_row["passage_count"]==sum(books[e]["info"]["expected"] for e in selected)
                    and not coverage_row["partial"],"different_coverage")
            found = set()
            for row in result["rows"]:
                ed = str(row["edition_id"])
                original = rows[ed]
                pos = original["chunk_metadata"]["Evidence"]
                require(ed in selected and ed not in found and row["id"]==pos["Window"]
                        and row["anchor_id"]==pos["Anchor"] and row["locator"]["exact"]==
                        row["text"]==original["content"] and row["locator"]["reader_url"],"wrong_source")
                found.add(ed)
            require(found==set(selected),"control_dropped")
            counts[label] += 1
            counts["hydrated"] += len(found)
            if label!="single" or counts["single"]%4==0:
                refresh()
                print("checked",label,len(selected),len(found),counts["single"],flush=True)
            sleep(.12)
        private = [k for k,b in books.items() if b["access"]=="registered"]
        public = [k for k,b in books.items() if b["access"]=="public"]
        for mixed in ([private[0]], [public[0],private[0]], list(books)):
            route = EditionChannel(None,mixed,books,g,forbidden,check)
            denied = route.retrieve("范围校验", keyword_only=True)
            require(not route.calls and not denied["rows"] and denied["warnings"][0]["code"]==
                    "provider_scope_changed", "scope_not_denied")
            counts["denied"] += 1
    refresh()
    require(program==signature(), "changed_code")
    report = dict(transport="reconstructed",code=program,counts=dict(counts),
                  other=timings,single_median_sql=median(sql[:58]),
                  requests=len(times),model_calls=0,windows=150562,publication=False,grades=None,
                  p50_ms=median(times),p95_ms=sorted(times)[ceil(len(times)*.95)-1])
    stamp = key(report)
    store.put(stamp,report)
    require(report==store.get(stamp),"receipt")
    print("channel-controls",stamp,dict(counts),report["p50_ms"],report["p95_ms"],
          timings,report["single_median_sql"],flush=True)


if __name__ == "__main__":
    safe(lambda:session.protected("edition-channel-check",False,exercise))

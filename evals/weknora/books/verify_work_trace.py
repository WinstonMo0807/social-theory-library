"""All publisher-page and quotation clues in the real reverse lookup. Never infer a citation."""
from collections import Counter
from pathlib import Path
from time import monotonic,sleep
from unittest.mock import patch

from scholar.edition_trial import session,StrictProbe,valid,key,sha


def exercise(check,store):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.discovery_sources import source_queryset
    from catalog.models import Page,RevisionPage
    from catalog.services.research import work_mentions as wm
    from d2_work import shelf
    from d2_four import summary
    from d2_scholar_trial import limited
    from resource_cycle import app
    import work_trace_desk as trace
    import research_desk as api
    import context_desk as ui
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","db_not_readonly")
    def program():
        return {p.name:sha(p) for p in (Path(f) for f in
            (__file__,trace.__file__,wm.__file__,api.__file__,ui.__file__,trace.metadata.__file__,
             app/"build.py",app/"Sources/WorkTrace.swift"))}
    before=program()
    admin,reader=(get_user_model().objects.get(username="stl-test-"+x,is_active=True)
                  for x in ("admin","reader"))
    watch,budget=limited(store,check)
    books,acl,current=shelf(watch)
    catalog=ui.artifact(ui.WORK_MENTIONS)
    rows={r[-1]:(work,ed,r) for work,sources in catalog["links"].items() for ed,rr in sources.items()
          for r in rr if {"quotes","pages"}&r[7].keys()}
    cards=trace.metadata.publications({i["edition"]:i for i in books},acl)
    labels_audit=Counter()
    volumes={}
    for ed,work,s,asset,rev in source_queryset("edition",acl).filter(pk__in=cards.keys()).values_list(
            "pk","work_id","active_catalog_revision__snapshot","active_catalog_revision__reader_asset_id",
            "active_catalog_revision__document_revision_id").iterator(chunk_size=4):
        watch()
        card=cards[str(ed)]
        info=s["edition"]
        valid(card["title"]==s["work"]["title"] and all(str(info[k]) in card["imprint"] for k in
             ("version_label","publisher","publication_year")),"incomplete_imprint")
        volumes.setdefault(str(work),[]).append((str(ed),card["imprint"]))
        frozen=dict(RevisionPage.objects.filter(document_revision_id=rev).values_list("page_number","printed_label"))
        pages=list(Page.objects.filter(asset_id=asset).values_list("index","printed_label","label_source","is_label_manual"))
        valid(len(pages)==len(frozen) and {n for n,*_ in pages}==set(frozen),"unaligned")
        for n,pl,kind,manual in pages:
            if pl and pl==frozen[n]:
                labels_audit["same_"+kind]+=1
            elif not frozen[n] and pl and not manual and kind in ("ocr","sequence"):
                labels_audit["candidate_"+kind]+=1
            else:
                labels_audit["other"]+=1
    pairs=[v for v in volumes.values() if len(v)>1]
    valid(len(cards)==58 and len(volumes)==57 and len(pairs)==1 and len({v[1] for v in pairs[0]})==2,"volumes")
    valid(len({c["caption"] for c in cards.values()})==58,"duplicate_caption")
    print("editions",len(cards),"works",len(volumes),"labels",sum(labels_audit.values()),dict(labels_audit),flush=True)
    seeds={}
    for mode in ("work_pages","work_quotes"):
        req=dict(op="researchDesk",context=True,role=mode,query="",editions=[])
        while True:
            watch()
            result=api.serve(admin,req)
            valid({b["id"]:b["title"] for b in result["shelf"]}=={
                ed:card["caption"] for ed,card in cards.items()},"shelf_edition")
            for hit in result["hits"]:
                seed=hit["workTrace"]
                valid(seed["id"]==hit["id"] and seed==seeds.setdefault(hit["id"],seed),"different_proof")
            cursor=result["cursor"]
            if not cursor:
                break
            req.update(stamp=result["stamp"],cursor=[cursor["ordinal"],cursor["edition"]])
    valid(rows.keys()==seeds.keys() and seeds,"missing_seeds")
    stats=Counter()
    timings=[]
    receipts={}
    def invoke(seed,offset=0,stamp=None):
        watch()
        t0=monotonic()
        request=dict(op="researchDesk",workTrace=seed,offset=offset)
        if stamp is not None:
            request.update(stamp=stamp)
        packet=api.serve(admin,request)
        valid(len(packet["stamp"])==64 and (stamp is None or stamp==packet["stamp"]),"stamp")
        timings.append(round((monotonic()-t0)*1000,2))
        watch()
        valid(packet["id"]==seed["id"] and packet["offset"]==offset and
              packet["citationVerified"] is None and packet["publication"] is False,"overclaim")
        return packet
    for j,(uid,seed) in enumerate(seeds.items(),1):
        work,ed,entry=rows[uid]
        got=invoke(seed)
        result=list(got["results"])
        while len(result)<got["total"]:
            more=invoke(seed,len(result),got["stamp"])
            valid(more["stats"]==got["stats"] and more["results"],"lost_page")
            result.extend(more["results"])
        wanted=[i for i in sorted(books,key=lambda b:b["edition"]) if i["work"]==work]
        valid([r["id"] for r in got["stats"]]==[i["edition"] for i in wanted] and
              got["total"]==len(result)==len({r["id"] for r in result}),"wrong_editions")
        n,pid,checksum,bounds,k,a,b,marks,_=entry
        raw=ui.RevisionPage.objects.get(pk=pid,content_hash=checksum,page_number=n).text
        def piece(kind,trim):
            if kind not in marks:
                return ""
            x,y=marks[kind]
            return raw[x+trim:y-trim]
        quote,number=piece("quotes",1),piece("pages",0)
        valid((got["quote"],got["printed"])==(quote,number) and
              quote in got["context"] and number in got["context"],"wrong_hint")
        stats.update(mentions=1,quotes=int(bool(quote)),pages=int(bool(number)))
        for i,item in enumerate(wanted,1):
            book=authorized_volume(item,acl,watch,raw_only=True)
            actual=[r for r in result if r["edition"]==i]
            exact={r["id"] for r in book.literal(quote,watch)} if quote else set()
            found={r["id"] for r in actual if r["kind"]=="exact"}
            valid(exact==found,"different_exact")
            stats.update(edition_checks=1,exact=len(exact),any_exact=int(bool(exact)),
                         repeated=int(len(exact)>1),no_exact=int(bool(quote) and not exact))
            labels=set(trace.labels(number)) if number else set()
            aligned={p.number for p in book.pages if (p.label or "").strip() in labels}
            jumps={r["pieces"][0]["target"]["page"] for r in actual if r["kind"]=="label"}
            valid(aligned==jumps,"wrong_printed_page")
            meta=got["stats"][i-1]
            valid(all(meta[k]==cards[item["edition"]][k] for k in ("imprint","credits","caption"))
                  and meta["checkedMapping"],"bad_edition")
            current_pages={n:(label,k,m) for n,label,k,m in Page.objects.filter(asset_id=item["asset"]).values_list(
                "index","printed_label","label_source","is_label_manual")}
            hints={n for n,(pl,k,m) in current_pages.items() if not m and k in ("ocr","sequence")
                   and not book.pages[n-1].label and pl.strip() in labels}
            returned={r["pieces"][0]["target"]["page"] for r in actual if r["kind"]=="suggestion"}
            valid(returned==hints and not jumps.intersection(hints) and meta["suggestions"]==len(hints)
                 and meta["labels"]==len(jumps),"suggestion_leak")
            stats.update(suggestions=len(hints),only_hint=int(bool(hints) and not jumps))
            stats.update(label_hits=len(jumps),has_label=int(bool(jumps)),missing_label=int(bool(number) and not jumps))
            for match in actual:
                selected=[]
                for part in match["pieces"]:
                    address=part["target"]
                    p=book.pages[address["page"]-1]
                    valid(address["asset"]==item["asset"] and address["revision"]==item["rev"]
                          and p.key==part["id"] and (p.label or "")==part["printed"],"bad_target")
                    pl,k,m=current_pages[p.number]
                    if match["kind"]=="label":
                        valid(part["currentSource"]==Page.LabelSource(k).label and pl==p.label and not part["suggested"],
                              "source_conflict")
                        stats["labels_"+k]+=1
                    elif match["kind"]=="suggestion":
                        valid(part["currentSource"]==Page.LabelSource(k).label and pl==part["suggested"]
                              and not part["printed"],"wrong_hint")
                        stats["hint_"+k]+=1
                    else:
                        valid(match["kind"] in ("spacing","exact"),"not_text")
                        l,r=part["start"],part["end"]
                        valid(p.text[l:r]==part["exact"] and p.text[:l].endswith(part["before"])
                              and p.text[r:].startswith(part["after"]),"different_words")
                        selected.append((p.number,l,r))
                if selected:
                    proof=book.evidence(selected)
                    valid(proof["id"]==match["id"] and
                          "".join("".join(book.verify(proof)).split())=="".join(quote.split()),"wrong_original")
                    stats["spacing"]+=int(match["kind"]=="spacing")
            del book
        receipts[uid]=key(got)
        if j%4==0:
            current()
            budget.measure(j,"work-trace")
            print("checked",j,flush=True)
            sleep(.25)
    def reject(user,request,error=ValueError):
        try:
            api.serve(user,request)
        except error:
            stats["rejected"]+=1
        else:
            raise ValueError("accepted")
    req=dict(op="researchDesk",workTrace=seed,offset=0)
    reject(reader,req,PermissionError)
    for mutation in (dict(offset=True),dict(offset=120000),dict(decision={}),
                     dict(workTrace=dict(seed,id="0"*64)),dict(workTrace=dict(seed,seal="0"*64)),
                     dict(workTrace=dict(seed,editions=[ed]))):
        reject(admin,dict(req,**mutation))
    reject(admin,dict(req,stamp="0"*64))
    valid(invoke(seed,stamp=got["stamp"])==got,"repeat")
    original=trace.metadata.page_map
    calls=[]
    def edit_during_check(*args):
        mapping=original(*args)
        calls.append(1)
        if len(calls)>len(wanted):
            mapping[1]=("NEW","sequence",False)
        return mapping
    with patch.object(trace.metadata,"page_map",edit_during_check):
        reject(admin,req)
    valid(len(calls)>len(wanted),"no_recheck")
    with patch.object(trace.metadata,"has_capability",return_value=False):
        reject(admin,dict(req,stamp=got["stamp"]))
        hidden=invoke(seed)
        valid(not any(r["checkedMapping"] or r["suggestions"] for r in hidden["stats"]) and
              not any(p["suggested"] or p["currentSource"] for r in hidden["results"] for p in r["pieces"]),
              "mapping_privacy")
    for selected,_ in pairs[0]:
        chosen=api.serve(admin,dict(op="researchDesk",context=True,role="work_mentions",
                                    editions=[selected],query="",expand=False))
        valid(not chosen["hits"] and {r["id"] for r in chosen["shelf"] if r["info"]!="范围外"}=={selected},
              "volume_not_isolated")
        stats["volume_singles"]+=1
    pair=[ed,wanted[0]["edition"]]
    pair_view=api.serve(admin,dict(op="researchDesk",context=True,role="work_quotes" if quote else "work_pages",
                                   editions=pair,query="",expand=False))
    scoped=next(h for h in pair_view["hits"] if h["id"]==uid)
    pair_packet=invoke(scoped["workTrace"])
    valid([s["id"] for s in pair_packet["stats"]]==pair[1:],"not_scoped")
    current()
    valid(program()==before,"code_changed")
    receipt=dict(source=ui.WORK_MENTIONS,rows=receipts,stats=dict(stats),code=before,
                 milliseconds=summary(timings),models=0,adjudications=None,publication=False,
                 pageLabels=dict(labels_audit),cards=key(cards))
    proof=key(receipt)
    store.put(proof,receipt)
    valid(store.get(proof)==receipt,"missing_report")
    print("checked-trace",proof,dict(stats),receipt["milliseconds"],flush=True)


if __name__=="__main__":
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("work-trace",False,exercise))

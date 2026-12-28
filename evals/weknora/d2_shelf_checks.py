"""Live scope controls, separate from evaluation of semantic relevance.

The first and middle windows are known controls. Reuse indexed vectors in memory.
No inference, no book data in output, no role changes in either system.
"""
from collections import defaultdict
from statistics import median
from math import ceil
import time

import d2_shelf_online as online
from d2_bound_service import BASE,ROOT,FOLDER,read,check,run,log,freeze,sha,safe,binding
from d2_bound_online import PIN
from d2_shelf_scope import NAMES,meter,confinement
from d2_shelf_packets import bp


def load(c,config,store):
    from readonly import g
    from catalog.models import Asset
    from catalog.services.retrieval.compiled_evidence import identity
    from d2_bound_service import NAME
    docs,items,statuses,refresh=bp.inputs(c.guard,store)
    conf,_,ordered,authorize=online.sp.scope(c.guard,store)
    pilot=FOLDER/"public-packets.json"
    check(sha(pilot)==PIN,"pilot")
    approvals=[dict(read(pilot),access="public")]+online.checked()
    indexed=[bp.selected(items)]+ordered
    check(len(approvals)==len(indexed)==58,"shelf_size")
    targets=[approvals[0]["binding"]]+list(conf["targets"].values())
    def isolated():
        refresh()
        confinement()
        for b,name in zip(targets,[NAME]+[conf["targets"][v]["name"] for v in conf["targets"]],strict=True):
            check(b==binding(c,config,name),"isolation")
        check(len({b["kb"] for b in targets})==3 and
              {b["name"] for b in targets}=={NAME,*NAMES.values()},"locations")
    isolated()
    for level in NAMES:
        inventory=online.inventory(c,approvals[1:],level)
        check(set(inventory)=={online.document(a) for a in approvals[1:] if a["access"]==level}
              and all(inventory.values()),"incomplete")
    books,ids,controls={},{},{}
    for idx,(a,it) in enumerate(zip(approvals,indexed,strict=True)):
        c.guard()
        if idx:
            authorize(it)
            file=online.DONE/(a["document"]+".json")
            proof=read(file)
            check(not file.is_symlink() and proof["document"]==online.document(a)
                  and proof["source"]==online.PACKETS and proof["count"]==a["count"]
                  and a["binding"]==conf["targets"][it["access"]],"checkpoint")
        ed=it["edition"]
        ptr=docs["books"][ed]
        plan=store.get(ptr["key"])
        info=plan["info"]
        check(identity(plan)==ptr["body"] and plan["source_complete"] and
              bp.plans.snapshot(g,it)==info and info["expected"]==a["count"] and
              info["document"]==a["document"] and it["access"]==a["access"],"source")
        file_hash=Asset.objects.values_list("sha256",flat=True).get(pk=it["asset"])
        source=dict(Document=info["document"],Work=it["work"],Edition=ed,Asset=it["asset"],
                    Revision=it["rev"],Publication=it["revision"],Access=it["access"],
                    TextHash=info["text_hash"],FileHash=file_hash,Model=info["model"],Count=info["expected"])
        online.doc_state(c,a,source,it["title"],True)
        books[ed]=dict(info=info,kb=a["binding"]["kb"],access=it["access"],file_hash=file_hash,complete=True)
        ids[ed]=online.document(a)
        rows=plan["groups"][len(plan["groups"])//2]["rows"]
        row=rows[len(rows)//2]
        controls[ed]=(row[0],bp.vectors(g,it,[row])[0])
    check(len(books)==len(set(ids.values()))==58 and {"registered","public"}<=set(statuses),"ambiguous")
    return books,ids,controls,refresh,isolated


def quantiles(ms):
    return dict(n=len(ms),p50=round(median(ms),1),p95=round(sorted(ms)[ceil(.95*len(ms))-1],1))


def exercise(c,config,folder,sample):
    from readonly import g
    from theory_jobs import Archive
    from d2_model_probe import usage
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval.edition_search import search
    before=meter(c)
    offset=(ROOT/"usage.jsonl").stat().st_size
    with Archive(BASE/"artifacts") as store:
        books,ids,controls,refresh,isolated=load(c,config,store)
    user=get_user_model().objects.get(username="stl-test-reader",is_active=True)
    everyone=[e for e,b in books.items() if b["access"]=="public"]
    login=[e for e,b in books.items() if b["access"]=="registered"]
    both=[everyone[0],login[0]]
    pairs=defaultdict(list)
    for e,b in books.items():
        pairs[b["info"]["source"]["work"]].append(e)
    versions,=[p for p in pairs.values() if len(p)>1]
    check((len(everyone),len(login),len(versions),len(pairs))==(11,47,2,57),"coverage")
    def authorize():
        refresh()
        user.refresh_from_db(fields=["is_active"])
        check(user.is_active,"withdrawal")
    denied=[]
    def forbidden(*args,**kwargs):
        denied.append(True)
        raise RuntimeError("invalid_request")
    for selection in (both,login[:1],list(books)):
        try:
            search(forbidden,None,selection,books,g,"社会理论",authorize,mode="keyword")
        except ValueError as exc:
            check(str(exc)=="scope_unavailable" and not denied,"not_denied")
        else:
            raise RuntimeError("unauthorized")
    log(folder,"before_send",denials=3,requests=len(denied))
    trials=[]
    def control(label,chosen,principal,*,probe=None,query="",mode="vector"):
        vector=key=None
        if probe is not None:
            check(probe in chosen,"probe")
            key,vector=controls[probe]
        calls=[]
        def request(method,path,json):
            c.guard()
            expected=sorted({books[z]["kb"] for z in chosen})
            check(method=="POST" and path=="knowledge-bases/"+expected[0]+"/hybrid-search" and
                  json["knowledge_base_ids"]==expected and json["knowledge_ids"]==sorted(ids[z] for z in chosen)
                  and json["skip_context_enrichment"] and not calls,"pre_request")
            start=time.monotonic()
            response=c.session.post(path,json=json).raise_for_status().json()
            calls.append((time.monotonic()-start)*1000)
            return response
        c.guard()
        start=time.monotonic()
        rows=search(request,principal,chosen,books,g,query,authorize,mode=mode,vector=vector)
        elapsed=(time.monotonic()-start)*1000
        positions=[str(row["id"]) for row in rows]
        check(len(calls)==1 and (mode=="keyword" or rows),"empty")
        trials.append(dict(group=label,editions=len(chosen),returned=len(rows),
                          rank=positions.index(key)+1 if key in positions else None,
                          total=round(elapsed,2),http=round(calls[0],2)))
        time.sleep(.18)
    for i,e in enumerate(books):
        if i%8==0:
            isolated()
            check(sample("single"),"service")
        control("single",[e],None if e in everyone else user,probe=e)
    log(folder,"singles",count=len(trials),returned=sum(r["returned"] for r in trials))
    for label,selection,principal,probes in (
        ("anonymous",everyone,None,[everyone[0],everyone[-1]]),
        ("mixed_pair",both,user,both),("versions",versions,user,versions),
        ("full",list(books),user,[everyone[0],everyone[-1],login[-1]])):
        isolated()
        check(sample(label),"health")
        for ed in probes:
            control(label,selection,principal,probe=ed)
        for question in ("社会结构","社会行动","劳动分工"):
            control(label+"_keyword",selection,principal,mode="keyword",query=question)
        log(folder,label,through=len(trials))
    isolated()
    check(meter(c)==before and not usage(ROOT/"usage.jsonl",offset) and sample("final"),"side_effects")
    freeze(folder/"scopes.json",dict(source=online.PACKETS,trials=trials))
    for name in dict.fromkeys(t["group"] for t in trials):
        group=[r for r in trials if r["group"]==name]
        log(folder,"group",group=name,queries=len(group),rows=sum(r["returned"] for r in group),
            recovery=sum(r["rank"] is not None for r in group) if not name.endswith("_keyword") else None)
    log(folder,"summary",returned=sum(t["returned"] for t in trials),models=0,
        total_ms=quantiles([t["total"] for t in trials]),http_ms=quantiles([t["http"] for t in trials]))


if __name__=="__main__":
    safe(lambda:run("shelf-scope-search",exercise))

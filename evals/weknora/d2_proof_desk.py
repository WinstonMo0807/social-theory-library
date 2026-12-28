"""Verify the read-only path from current Mac research results into local working notes."""
from collections import Counter
import os
from pathlib import Path
from statistics import median
from math import ceil
from time import monotonic,sleep
from urllib.parse import urlparse,parse_qs
from pressure_guard import TrialGuard


def verify(guard):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    import research_desk as desk,context_desk as ctx,proof_desk as app
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure
    root=Path(os.environ["ST"]).resolve()
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
        Path(module.__file__).resolve().is_relative_to(root) for module in (app,desk,ctx,app.ep,app.witness,
        app.wording_desk,app.ep.wording)),"package")
    with connection.cursor() as cur:
        cur.execute("SHOW transaction_read_only")
        ensure(cur.fetchone()[0]=="on","readonly")
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    manifest=ctx.artifact(ctx.MANIFEST)
    who,access,available=ctx.authorized(admin,manifest,[])
    index=ctx.artifact(app.wording_desk.RECEIPT)
    ensure(set(available)==set(index["books"]) and len(available)==58,"scope")
    counts=Counter()
    timers=[]
    tested=set()

    def check():
        guard()
        if ctx.action(ctx.BASE)!="release":
            raise InterruptedError("operator")

    def request(item,origin):
        return dict(proofSheet=True,origin=origin,stamp=item["revision"],revision=item["rev"],edition=item["edition"])

    def verify_one(item,req):
        check()
        t=monotonic()
        reply=desk.serve(admin,req)
        timers.append(round((monotonic()-t)*1000,1))
        ensure(reply["reviewRequired"] is True and reply["records"],"unmarked")
        pages={n:text for n,text in RevisionPage.objects.filter(document_revision_id=item["rev"],
            page_number__in=[r["physical"] for r in reply["records"]]).values_list("page_number","text")}
        for r in reply["records"]:
            page=pages[r["physical"]]
            url=urlparse(r["url"])
            ensure(url.scheme=="https" and url.netloc=="books.winstonmo.com" and url.path=="/reader/"+item["asset"]
                  and parse_qs(url.query,strict_parsing=True)==dict(anchor=[r["id"]],page=[str(r["physical"])],
                      revision=[item["rev"]]) and not url.fragment and r["uses"]>=1,"wrong_url")
            ensure(page[r["start"]:r["end"]]==r["exact"] and r["ranges"] and all(
                r["start"]<=x["start"]<x["end"]<=r["end"] and x["label"] for x in r["ranges"]),"exact")
            counts["links"]+=1
        counts["notes"]+=1
        counts["several"]+=len(reply["records"])>1
        counts["whitespace"]+=reply["blanks"]>0
        tested.add(item["edition"])
        return reply

    for role in ("naming","speech"):
        listing=desk.serve(admin,dict(context=True,editions=[],role=role,query="",expand=False))
        hit=listing["hits"][0]
        selection=hit["selection"]
        item=available[hit["edition"]]
        req=request(item,hit["id"])
        ensure(all(selection[k]==req[k] for k in ("stamp","revision","edition")),"call_site")
        verify_one(item,req)
        counts["from_"+role]+=1
        for user,wrong,exc in ((reader,req,PermissionError),(admin,dict(req,stamp="withdrawn"),ValueError),
                                (admin,dict(req,revision="previous"),ValueError),(admin,dict(req,origin="missing"),ValueError)):
            try:
                desk.serve(user,wrong)
            except exc:
                counts["denied"]+=1
            else:
                raise ValueError("accepted_invalid")
    attachment=ctx.artifact(ctx.artifact(app.INDEX)["input"])
    for i,(ed,item) in enumerate(sorted(available.items())):
        def load(ptr):
            return ctx.artifact(ptr["key"],ptr["body"])
        evidence=load(attachment["books"][ed])
        rows=load(index["books"][ed])["rows"]
        row=max(rows,key=lambda r:(any(evidence["proofs"][k]["missing"] for k in r["refs"]),
                    len(r["roles"]["context"][1]),len(r["roles"])))
        verify_one(item,request(item,row["origin"]))
        if not (i+1)%12:
            print("books",i+1,flush=True)
        sleep(.12)
    ensure(len(tested)==58 and counts["denied"]==8 and counts["whitespace"] and counts["several"],"incomplete")
    ensure((who,access,available)==ctx.authorized(admin,manifest,[]),"stale")
    print("notes",dict(counts),"editions",len(tested),"p50_ms",round(median(timers),1),
          "p95_ms",sorted(timers)[ceil(.95*len(timers))-1])


if __name__=="__main__":
    try:
        with TrialGuard(Path.home()/".local/share/stl/weknora-standard/d2-20261225","proof-desk") as monitor:
            verify(monitor.check)
    except Exception as exc:
        import traceback
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-6:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

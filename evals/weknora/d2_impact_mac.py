"""Compare correction previews in the signed reader with withdrawals rebuilt from source."""
from collections import Counter
from pathlib import Path
from time import monotonic,sleep,time_ns
from unittest.mock import patch
import json
import os
import traceback

from pressure_guard import TrialGuard


def verify(base,root,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    import research_desk as desk,context_desk as ctx,proof_desk as app
    from catalog.services.academic_reading import ensure,digest

    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in
        (app,desk,ctx,app.ep,app.witness,app.correction_impact)),"package")
    with connection.cursor() as cur:
        cur.execute("SHOW transaction_read_only")
        ensure(cur.fetchone()[0]=="on","readonly")
    def check():
        monitor.check()
        if ctx.action(base)!="release":
            raise InterruptedError
    check()
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    manifest=ctx.artifact(ctx.MANIFEST)
    who,access,available=ctx.authorized(admin,manifest,[])
    source=ctx.artifact(app.wording_desk.RECEIPT)
    ensure(set(available)==set(source["books"]) and len(available)==58,"scope")
    counts=Counter()
    times=[]
    output=[]
    for n,(ed,item) in enumerate(available.items(),1):
        check()
        ptr=source["books"][ed]
        records=ctx.artifact(ptr["key"],ptr["body"])["rows"]
        sample=max(records,key=lambda r:(bool(r["speech"]),len(r["roles"]["context"][1]),len(r["roles"])))
        request=dict(proofSheet=True,origin=sample["origin"],stamp=item["revision"],revision=item["rev"],edition=ed)
        if n==1:
            for user,req in [(reader,request),(admin,dict(request,revision="stale")),
                             (admin,dict(request,stamp="old")),(admin,dict(request,origin="foreign"))]:
                try:
                    desk.serve(user,req)
                except (PermissionError,ValueError):
                    counts.update(rejected=1)
                else:
                    raise AssertionError
        # Observe the live constructor arguments without substituting any source, graph or response.
        original=app.witness.PageProjection
        args=[]
        def observe(*a,**kw):
            obj=original(*a,**kw)
            args.append((a,obj))
            return obj
        start=monotonic()
        with patch.object(app.witness,"PageProjection",side_effect=observe):
            packet=desk.serve(admin,request)
        times.append(round(1000*(monotonic()-start)))
        ((bundle,rows,book,locs,_),view),=args
        ensure(ed==book.source["edition"] and packet["reviewRequired"] and packet["records"],"wrong_packet")
        impact=app.correction_impact.CorrectionImpact(book,view,bundle["anchors"],check)
        blocks={b["id"]:view.draft(b["id"]) for b in view.graph.collection(kind="wiki_block")}
        ensure(len(blocks)==len(rows) and {x["id"] for x in records}==view.rows.keys(),"live")
        used={}
        all_roles=[]
        for block,draft in blocks.items():
            for origin,src in draft["sources"].items():
                for role,edge in src["roles"].items():
                    ref=book.evidence(edge["spans"])
                    used[ref["id"]]=ref
                    all_roles.append((block,origin==draft["focus"],edge["spans"]))
        chosen=None
        stats=Counter(books=1,blocks=len(blocks),references=len(used))
        for i,(uid,selection) in enumerate(sorted(used.items())):
            if not i%32:
                check()
            result=impact.inspect(selection)
            own,via=set(),set()
            for block,primary,ranges in all_roles:
                if any(k==s["page_number"] and a<s["end"] and b>s["start"]
                       for k,a,b in ranges for s in selection["segments"]):
                    (own if primary else via).add(block)
            ensure(set(result["direct"])==own and set(result["via"])==via-own and
                   set(result["overlap"])==own|via,"different_literal")
            stats.update(broader_anchor=int(len(result["recheck"])>len(result["overlap"])),
                         broader_page=int(len(result["page"])>len(result["recheck"])),
                         indirect=int(bool(via-own)),multi=int(len(result["overlap"])>1),
                         cross=int(len(selection["segments"])>1),spaces=int(bool(result["witnesses"])))
            rank=(bool(via-own),len(result["recheck"])-len(own|via),bool(result["witnesses"]),
                  len(selection["segments"]),len(result["page"])-len(result["recheck"]),uid)
            if chosen is None or rank>chosen[0]:
                chosen=(rank,selection,result)
        focus,=[k for k,v in blocks.items() if v["focus"]==sample["id"]]
        for record in packet["records"]:
            for span in record["ranges"]:
                ref=book.evidence([(record["physical"],span["start"],span["end"])])
                ensure(span["impact"]==impact.summary(ref,focus),"wrong_preview")
                stats.update(displayed=1)
        _,sel,r=chosen
        for category,off in (("overlap",r["references"]),("recheck",r["references"]+r["anchors"]+r["witnesses"]),
                             ("page",[s["page_id"] for s in sel["segments"]])):
            check()
            filtered=original(bundle,rows,book,locs,check,withdrawn=off)
            kept={b["id"] for b in filtered.graph.collection(kind="wiki_block")}
            ensure(kept==set(blocks)-set(r[category]) and all(filtered.draft(b)==blocks[b] for b in kept)
                   and all(filtered.draft(b) is None for b in r[category]),"predicted_effect")
            stats.update(simulations=1)
            stats["hidden_"+category]+=len(r[category])
        restored=original(bundle,rows,book,locs,check)
        ensure({b["id"]:restored.draft(b["id"]) for b in restored.graph.collection(kind="wiki_block")}
               ==blocks,"changed_history")
        output.append(digest([book.snapshot,r,stats]))
        counts.update(stats)
        if not n%4:
            print("books",n,counts["references"],counts["simulations"],flush=True)
            sleep(.2)
    check()
    ensure((who,access,available)==ctx.authorized(admin,manifest,[]) and counts["blocks"]==2260 and
           counts["references"]==7803 and counts["simulations"]==174,"shelf_changed")
    times.sort()
    receipt=dict(source=app.INDEX,state="simulated",code=app.code(app.correction_impact),sealed=digest(output),
                 counts=dict(counts),p50=times[(len(times)-1)//2],p95=times[(95*len(times)-1)//100])
    with (base/("impact-check-"+str(time_ns())+".json")).open("x") as f:
        json.dump(receipt,f)
        print(Path(f.name).name,receipt,flush=True)


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"mac-impact") as monitor:
            verify(base,Path(os.environ["ST"]).resolve(),monitor)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-6:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

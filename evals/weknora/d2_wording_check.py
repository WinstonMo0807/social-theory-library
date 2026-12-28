"""Read back the signed application's payloads in a read-only session. Emit aggregates only."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic

from pressure_guard import TrialGuard


def exercise(root,base,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure,digest
    import research_desk as desk
    import context_desk as ctx
    import wording_desk as view

    def check():
        monitor.check()
        if ctx.action(base)!="release":
            raise InterruptedError("operator")
    check()
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,view,ctx,view.wp,view.wp.speech,view.wp.context_names,view.reading_extent)),"bundle")
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0]=="on","not read-only")
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    manifest=ctx.artifact(ctx.MANIFEST)
    report=ctx.artifact(view.RECEIPT)
    stats=Counter()
    elapsed=[]
    available=ctx.authorized(admin,manifest,[])[2]
    ensure(len(available)==58 and set(available)==set(report["books"]),"shelf")
    try:
        desk.serve(reader,dict(context=True,role="naming"))
    except PermissionError:
        stats["denied"]+=1
    else:
        raise ValueError("reader")
    samples={}
    spellings=defaultdict(dict)

    def lookup(role,eds,query=""):
        check()
        t=monotonic()
        reply=desk.serve(admin,dict(context=True,editions=eds,role=role,query=query,expand=False))
        elapsed.append(round((monotonic()-t)*1000))
        ensure(reply["hits"] and len(reply["shelf"])==58,"no hits")
        for h in reply["hits"]:
            ed=h["edition"]
            ensure(not eds or ed in eds,"unselected")
            ensure((role=="naming")==("wording" in h) and (not query or query==h["wording"]),"mismatch")
            ensure("reading" in h and h["reading"]["parts"],"missing")
            stats["hits"]+=1
            entry=available[ed]
            for part in h["reading"]["parts"]:
                loc=part["pageTarget"]
                ensure((loc["asset"],loc["revision"])==(entry["asset"],entry["rev"]),"stale")
                page=RevisionPage.objects.get(document_revision_id=entry["rev"],page_number=loc["page"])
                ensure(digest(page.text)==page.content_hash and
                       page.text[part["start"]:part["end"]]==part["exact"],"wrong evidence")
                stats["parts"]+=1
        return reply["hits"]

    for ed,item in available.items():
        check()
        p=report["books"][ed]
        data=ctx.artifact(p["key"],p["body"])
        rows=data["rows"]
        nums={n for r in rows for _,segs in r["roles"].values() for n,_,_ in segs}
        pages={p.page_number:p for p in RevisionPage.objects.filter(
            document_revision_id=item["rev"],page_number__in=nums).only(
                "document_revision_id","text","content_hash","page_number")}
        for i,row in enumerate(rows):
            if not i%32:
                check()
            result=view.display(item,row,pages)
            stats["display"]+=1
            stats["segments"]+=len(result["parts"])
            for part in result["parts"]:
                if part["role"]==view.LABELS["extent"]:
                    page=pages[part["pageTarget"]["page"]]
                    ensure(page.text[part["start"]:part["end"]]==part["exact"],"wrong extension")
                    stats["extended"]+=1
                    stats["extended_naming"]+=int(bool(row["term"]))
            ensure(all(p["exact"] and p["pageTarget"]["revision"]==item["rev"] for p in result["parts"]),"empty")
            if row["term"]:
                _,spans=row["roles"]["term"]
                (n,a,b),=spans
                spellings[row["term"]][item["work"]]=(ed,pages[n].text[a:b])
            if "reply" in row["roles"] or "physical_join" in row["flags"]:
                samples.setdefault("reply" if "reply" in row["roles"] else "join",(ed,row))
        stats["editions"]+=1
    ensure(stats["display"]==2260 and len(spellings)==1472 and len(samples)==2,"coverage")
    names=lookup("naming",[])
    lookup("speech",[])
    lookup("naming",[names[0]["edition"]],names[0]["wording"])
    shared=[v for v in spellings.values() if len(v)>1]
    ensure(len(shared)==42,"cross-book")
    for mapping in shared[:3]:
        a,b=list(mapping.values())[:2]
        hits=lookup("naming",[a[0],b[0]],a[1])
        ensure({a[0],b[0]}=={h["edition"] for h in hits} and a[1]==b[1],"scope")
        stats["pairs"]+=1
    for kind,(ed,row) in samples.items():
        packet=dict(id=row["origin"],edition=ed)
        if row["term"]:
            packet["wording"]=next(iter(spellings[row["term"]].values()))[1]
        view.attach([packet],{ed:available[ed]},ctx.artifact,manifest["scope"],ctx.SPEECH,ctx.WORDING,check)
        parts=packet["reading"]["parts"]
        if kind=="reply":
            ensure(any(v["role"]==view.LABELS["reply"] for v in parts),"reply")
        else:
            ensure(len({v["pageTarget"]["page"] for v in parts})>1,"join")
        stats[kind]+=1
    check()
    ensure(ctx.authorized(admin,manifest,[])[2]==available,"revision changed")
    return dict(counts=dict(stats),elapsed=elapsed,receipt=view.RECEIPT)

def main():
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    with TrialGuard(base,"wording-bundle") as monitor:
        result=exercise(Path(os.environ["ST"]).resolve(),base,monitor)
    raw=json.dumps(result,sort_keys=True).encode()
    key=sha256(raw).hexdigest()
    with (base/("wording-bundle-"+key+".json")).open("xb") as out:
        out.write(raw)
    print(key,result)


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

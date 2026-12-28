"""Packaged Mac bridge lookup, with first/middle/last samples from every authorized edition."""
import os
import sys
from pathlib import Path
from time import monotonic,sleep
from urllib.parse import urlparse,parse_qs

from d2_bound_service import BASE,TrialGuard,sha,safe,check
from d2_voice_control import protection
from d2_four import summary as quantiles


def main(guard):
    from readonly import g
    from django.db import connection
    from django.contrib.auth import get_user_model
    target=Path(os.environ["ST"]).resolve()
    source=Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"
    check(target.parent.parent.suffix==".app" and target.name=="Resources","app")
    for name in ("bridge.py","edition_desk.py","context_desk.py"):
        check(sha(target/name)==sha(source/name),"packaged")
    sys.path.insert(0,str(target))
    import edition_desk as app
    from catalog.services.retrieval import academic_exact,locators,research_review
    from catalog.services.knowledge_sources import digest
    check(all(Path(v.__file__).is_relative_to(target) for v in (app,academic_exact,locators,research_review)),"modules")
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        check(cursor.fetchone()[0]=="on","database")
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    guard()
    start=monotonic()
    records=app.catalog(admin)
    print("catalog",len(records),round(1000*(monotonic()-start),1),flush=True)
    check(len(records)==58 and len({r["kb"] for r in records})==3 and
          sum(r["level"]=="public" for r in records)==11,"catalog")
    docs={d:(e,p,entry,kb) for e,p,entry,kb,d in app._documents()}
    timings=[]
    bad=0
    for fn,error in ((lambda:app.catalog(reader),PermissionError),
                     (lambda:app.resolve(reader,[1],records[-1]["id"]),PermissionError),
                     (lambda:app.resolve(admin,[1],"00000000-0000-0000-0000-000000000000"),ValueError),
                     (lambda:app.resolve(admin,[1],records[-1]["kb"]),ValueError),
                     (lambda:app.resolve(admin,[1],records[0]["id"]+"?redirect"),ValueError)):
        try:
            fn()
        except error:
            bad+=1
        else:
            raise ValueError("denial")
    for record in records:
        guard()
        doc=record["id"]
        ed,ref,entry,kb=docs[doc]
        plan=app.artifact(ref["key"],ref["body"])
        src=plan["info"]["source"]
        windows=[r for group in plan["groups"] for r in group["rows"]]
        count=len(windows)
        check(src["edition"]==ed and record["kb"]==kb and record["level"]==src["access"] and
              record["count"]==count and record["label"],"menu")
        sample=[1,count//2+1,count]
        start=monotonic()
        found=app.resolve(admin,sample,doc)
        timings.append(round(1000*(monotonic()-start),2))
        for n,result in zip(sample,found,strict=True):
            k,page,a,b,anchor,checksum,_=windows[n-1]
            url=urlparse(result["url"])
            check((n,page,a,b,checksum)==(result["number"],result["physical"],result["start"],result["end"],
                  digest(result["quote"])) and url.scheme=="https" and url.netloc=="books.winstonmo.com"
                  and url.path=="/reader/"+src["asset"] and not url.fragment and
                  parse_qs(url.query,strict_parsing=True)==dict(page=[str(page)],anchor=[anchor],revision=[src["rev"]]),
                  "reader")
        try:
            app.resolve(admin,[count+1],doc)
        except ValueError:
            bad+=1
        else:
            raise ValueError("overflow")
        sleep(.08)
    guard()
    check(records==app.catalog(admin) and bad==63,"current")
    print("packaged",len(records),"links",3*len(records),"denied",bad,"triplets",quantiles(timings),flush=True)


if __name__=="__main__":
    with TrialGuard(BASE,"mac-shelf") as m:
        safe(lambda:main(lambda:protection(m.check)))

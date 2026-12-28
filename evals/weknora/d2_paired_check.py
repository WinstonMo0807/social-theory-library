"""Exercise the actual private Mac candidate. No human actions or raw passages in receipts."""
import json
from hashlib import sha256
from pathlib import Path
import os
import time

from pressure_guard import TrialGuard


def exercise(monitor,base,study="theory"):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from compilation_status import request
    import blind_review as review
    import research_desk as desk
    import context_desk as context
    from catalog.services.academic_reading import ensure,digest

    def check():
        monitor.check()
        if request(base)!="release":
            raise InterruptedError("operator")
    check()
    root=Path(os.environ["ST"]).resolve()
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in [review,desk,context]),"bundle")
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        ensure(cursor.fetchone()[0]=="on","read only")
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    statuses=review.access_for(review.citation_reader(admin))
    stamp,queue,scope=review.select_queue(study,statuses)
    ensure((study,stamp,len(queue)) in {("theory",review.PAIRED,908),("third",review.THIRD,458),
                                      ("terms",review.TERMS,479),("outline",review.OUTLINE,1033),
                                      ("route_chapter",review.ROUTE_CHAPTER,1112),
                                      ("route_excerpt",review.ROUTE_EXCERPT,1081)},
           "wrong study")
    ensure(len(scope)==58 and stamp!=review.MASKED and len(review.load_queue())==1689,"scope")
    def deny(user,params,exc):
        check()
        try:
            desk.serve(user,params)
        except exc:
            return
        raise ValueError("unexpected access")
    deny(reader,dict(blind=True,study=study),PermissionError)
    deny(admin,dict(blind=True,study="missing"),ValueError)
    first={}
    for i,(q,_) in enumerate(queue):
        first.setdefault(q,i)
    counted = study in ("outline", "route_chapter", "route_excerpt")
    ensure(len(first)==(24 if study=="theory" or counted else 12),"incomplete")
    count=0
    times=[]
    for q,i in first.items():
        check()
        c=queue[i][1]
        before=time.monotonic()
        row=desk.serve(admin,dict(blind=True,index=i,study=study))
        times.append(round((time.monotonic()-before)*1000))
        extra = {"completed","previouslyRead"} if counted else set()
        ensure(set(row)=={"id","question","title","exact","url","pages","index","total","saved"} | extra
               and row["id"]==c["id"] and row["question"]==q and row["total"]==len(queue)
               and row["index"]==i and not row["saved"] and row["exact"],"masked")
        if counted:
            ensure(0<=row["completed"]<=len(queue) and type(row["previouslyRead"]) is bool,"receipt")
        seed=dict(study=study,index=i,id=c["id"])
        result=desk.serve(admin,dict(supplement=seed))
        ensure(result["masked"] and not any(result[k] for k in ("words","sections","related","total")),
               "hint leak")
        focus=[]
        for part in result["local"]:
            n=part["target"]["page"]
            page=context.RevisionPage.objects.get(document_revision_id=c["revision"],page_number=n)
            a,b=part["start"],part["end"]
            ensure(part["target"]==dict(page=n,asset=c["asset"],revision=c["revision"]) and
                   0<=a<b<=len(page.text) and digest(page.text)==page.content_hash
                   and page.text[a:b]==part["text"],"mismatch")
            if part["kind"]=="focus":
                focus.append([n,a,b])
            count+=1
        ensure(focus==c["segments"],"moved")
    deny(admin,dict(supplement=dict(seed,study="original")),ValueError)
    deny(admin,dict(supplement=dict(seed,study="theory" if study=="third" else "third")),ValueError)
    deny(admin,dict(supplement=seed,cue="definition"),ValueError)
    deny(reader,dict(supplement=seed),PermissionError)
    for i in [0,844,1688]:
        check()
        val=desk.serve(admin,dict(blind=True,index=i))
        ensure(val["total"]==1689 and val["index"]==i,"old queue")
    check()
    return dict(review=stamp,questions=len(first),items=len(queue),pieces=count,old=3,negative=6,
                saved=0,open_ms=sorted(times),bundle=root.parents[2].name)


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    with TrialGuard(base,"paired-bundle") as guard:
        result=exercise(guard,base,os.environ.get("STL_REVIEW_BOOK","theory"))
    data=json.dumps(result,sort_keys=True).encode()
    key=sha256(data).hexdigest()
    with (base/("paired-bundle-"+key+".json")).open("xb") as out:
        out.write(data)
    print(key,result)

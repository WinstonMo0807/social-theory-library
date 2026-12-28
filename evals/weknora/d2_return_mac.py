"""Exercise the signed isolated package. No answers, grading, modifying calls, or login."""
import os
from pathlib import Path
import traceback
import time
from time import monotonic
from collections import Counter
from pressure_guard import TrialGuard

LOCK = "ef749ed81e143a3b1576cf2ca13518df9a55c6c73bd4e3a13d2cfd382b7e08b1"


def verify(root,base,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_reading import digest,ensure
    from catalog.models import RevisionPage
    import compilation_status as panel
    import return_desk as view
    import research_desk as desk
    import blind_review as blind
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,view,panel,view.ctx,view.ar,blind)), "package")
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0]=="on","read_only")
    def check():
        monitor.check()
        if panel.request(base)!="release":
            raise InterruptedError("operator")
    active = get_user_model().objects.filter(is_active=True)
    admin = active.get(username="stl-test-admin")
    reader = active.get(username="stl-test-reader")
    stats = Counter()
    def fetch(user=admin,**kw):
        check()
        result = desk.serve(user,dict(op="researchDesk",**kw))
        check()
        return result
    def deny(user,kind,**kw):
        try:
            fetch(user,**kw)
        except kind:
            stats["refusals"]+=1
        else:
            raise ValueError("unauthorized")
    lock = blind.read("return-study-1/questions.lock.json",LOCK)
    queries = blind.read("return-study-1/queries.json",lock["questions"])
    statuses = blind.access_for(blind.citation_reader(admin))
    _,queue,scope = blind.select_queue("return",statuses)
    ensure(len(queries)==24 and len(queue)==989 and len(scope)==58,"packet")
    browse = dict(context=True,role="return",editions=[],query="")
    review = dict(blind=True,study="return")
    deny(reader,PermissionError,**browse)
    deny(reader,PermissionError,**review)
    deny(admin,ValueError,**dict(browse,editions=list(scope)[:3]))
    deny(admin,ValueError,**dict(browse,editions=["invalid"]))
    times = []
    for i,query in enumerate(queries.values(),1):
        check()
        start = monotonic()
        result = fetch(**dict(browse,query=query))
        times.append(round((monotonic()-start)*1000))
        hits = result["hits"]
        forms = view.ar.quoted_terms(query)
        ensure(len(hits)<=3 and {r["id"] for r in result["shelf"]}==scope.keys(),"shelf")
        stats["empty"]+=int(not hits)
        for v in hits:
            check()
            s = v["selection"]
            page = RevisionPage.objects.get(document_revision_id=s["revision"],page_number=s["page"])
            ensure(v["edition"]==s["edition"] and s["stamp"]==scope[v["edition"]] and
                   page.content_hash==s["checksum"]==digest(page.text) and
                   page.text[s["start"]:s["end"]]==v["info"] and any(w in v["info"] for w in forms)
                   and v["pairLabel"] in view.LABELS.values() and (v["url"] or v["pageTarget"]),"bad_hit")
            stats["anchor" if v["url"] else "page"]+=1
        if hits and not stats["pair"]:
            ed = hits[0]["edition"]
            pair = [ed,next(k for k in scope if k!=ed)]
            scoped = fetch(**dict(browse,editions=pair,query=query))
            ensure(scoped["hits"] and all(h["edition"] in pair for h in scoped["hits"]),"pair")
            stats["pair"]=len(scoped["hits"])
            stale = dict(hits[0]["selection"],checksum="stale")
            deny(admin,ValueError,supplement=stale)
        if not i%4:
            print("questions",i,flush=True)
            time.sleep(.4)
    times.sort()
    print("times ms",times[11],times[22],times[-1],dict(stats),flush=True)
    first = fetch(**review)
    ensure(first["total"]==len(queue) and not first["saved"],"cursor")
    seen = set()
    for index,(prompt,candidate) in enumerate(queue):
        kind = "page" if "page_source" in candidate else "anchor"
        if kind=="anchor" and prompt in seen:
            continue
        if kind=="anchor":
            seen.add(prompt)
        result = fetch(**review,index=index)
        ensure(result["id"]==candidate["id"] and result["question"]==prompt and
               result["url"] and result["exact"] and result["pages"] and result["index"]==index
               and not result["saved"] and result["completed"]==first["completed"]
               and set(result)=={"question","exact","url","title","pages","index","id","total",
                                "saved","completed","previouslyRead"},"review")
        if not stats["review_"+kind]:
            seed = dict(study="return",id=result["id"],index=index)
            neighbors = fetch(supplement=seed)
            ensure(neighbors["masked"] and neighbors["local"] and not neighbors["words"] and
                   not neighbors["related"],"masked")
            deny(admin,ValueError,supplement=dict(seed,id="stale"))
        stats["review_"+kind]+=1
        n = stats["review_anchor"]+stats["review_page"]
        if n%4==0:
            time.sleep(.3)
        if n%24==0:
            print("queue",n,flush=True)
    ensure(stats["review_anchor"]==24 and stats["review_page"]==84,"incomplete_review")
    print("verified",dict(stats),"receipts",first["completed"],flush=True)


if __name__=="__main__":
    try:
        base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-return") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

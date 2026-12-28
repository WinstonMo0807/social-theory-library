"""Read-only operations app checks. Neither rank visibility nor grading is allowed in this trial."""
from collections import Counter
import json
import os
from pathlib import Path
import time
import traceback

from pressure_guard import TrialGuard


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
               (desk,view,panel,view.ctx,view.cr,view.ar,blind)),"package")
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
        ensure("decision" not in kw,"write")
        result = desk.serve(user,dict(op="researchDesk",**kw))
        check()
        return result
    def denied(user,kind,**kw):
        try:
            fetch(user,**kw)
        except kind:
            stats["denied"]+=1
        else:
            raise ValueError("unauthorized")
    def delay(i):
        if not i%4:
            check()
            time.sleep(.4)
        if not i%24:
            print("checked",i,flush=True)
    lock = blind.read("comparison-1/questions.lock.json",blind.PROMPTS)
    fields = blind.read("comparison-1/focus.json",lock["focus"])
    statuses = blind.access_for(blind.citation_reader(admin))
    stamp,queue,scope = blind.select_queue("comparison",statuses)
    ensure(len(fields)==24 and stamp==blind.COMPARISON and len(scope)==58,"cells")
    browse = dict(context=True,role="comparison",editions=[],query="",focus=["",""])
    review = dict(blind=True,study="comparison")
    denied(reader,PermissionError,**browse)
    denied(reader,PermissionError,**review)
    for bad in [dict(editions=list(scope)[:3]),dict(editions=["unknown"]),dict(focus=["test"]),
                dict(focus=["a"*161,"x"]),dict(allow=True)]:
        denied(admin,ValueError,**dict(browse,**bad))
    empty = fetch(**browse)
    ensure(len(empty["shelf"])==58 and not empty["hits"],"blank")
    times = []
    for i,(qid,item) in enumerate(fields.items(),1):
        check()
        options = dict(browse,query=item["word"],focus=item["questions"])
        start = time.monotonic()
        result = fetch(**options)
        times.append(round((time.monotonic()-start)*1000))
        hits = result["hits"]
        ensure(len(hits)<=3 and {r["id"] for r in result["shelf"]}==scope.keys() and
               len({r["pairLabel"] for r in hits})==len(hits),"shelf")
        stats["answered_slots"]+=len(hits)
        stats["empty"]+=int(not hits)
        for hit in hits:
            check()
            s = hit["selection"]
            page = RevisionPage.objects.get(document_revision_id=s["revision"],page_number=s["page"])
            ensure(hit["edition"]==s["edition"] and s["stamp"]==scope[hit["edition"]] and
                   page.content_hash==s["checksum"]==digest(page.text) and
                   page.text[s["start"]:s["end"]]==hit["info"] and item["word"] in hit["info"] and
                   hit["pairLabel"].endswith("待核") and (hit["url"] or hit["pageTarget"]),"bad_hit")
            stats["anchor" if hit["url"] else "page"]+=1
        if hits and not stats["pair"]:
            ed = hits[0]["edition"]
            pair = [ed,next(k for k in scope if k!=ed)]
            for subset in ([ed],pair):
                narrowed = fetch(**dict(options,editions=subset))
                ensure(narrowed["hits"] and all(v["edition"] in subset for v in narrowed["hits"]),"scope")
                stats["one" if len(subset)==1 else "pair"]=len(narrowed["hits"])
            denied(admin,ValueError,supplement=dict(hits[0]["selection"],checksum="stale"))
            ensure(not fetch(**dict(options,focus=[item["questions"][0]]*2))["hits"],"duplicate")
        delay(i)
    times.sort()
    first = fetch(**review)
    ensure(first["total"]==len(queue) and not first["saved"],"cursor")
    seen = set()
    for i,(question,candidate) in enumerate(queue):
        kind = "page" if "page_source" in candidate else "anchor"
        if kind=="anchor" and question in seen:
            continue
        if kind=="anchor":
            seen.add(question)
        res = fetch(**review,index=i)
        ensure(res["id"]==candidate["id"] and res["question"]==question and "第一问" in question
               and "第二问" in question and res["url"] and res["exact"] and res["pages"] and
               res["index"]==i and not res["saved"] and res["completed"]==first["completed"] and
               set(res)<={"question","exact","url","title","pages","index","id","total",
                         "saved","completed","previouslyRead","myReading"},"mask")
        if not stats["review_"+kind]:
            seed = dict(study="comparison",id=res["id"],index=i)
            local = fetch(supplement=seed)
            ensure(local["masked"] and local["local"] and not local["words"] and not local["related"],"source")
            denied(admin,ValueError,supplement=dict(seed,id="invalid"))
        stats["review_"+kind]+=1
        delay(stats["review_anchor"]+stats["review_page"])
    ensure(len(seen)==24 and stats["review_page"]==sum("page_source" in c for _,c in queue),"samples")
    for study in ("return","theory","original"):
        previous = fetch(blind=True,study=study,index=0)
        ensure(not previous["saved"] and "myReading" not in previous,"legacy")
    check()
    record = dict(assembly=root.parent.parent.parent.name,stamp=stamp,stats=dict(stats),total=len(queue),
                  completed=first["completed"],p50=times[11],p95=times[22],maximum=times[-1])
    with (base/("comparison-check-"+str(time.time_ns())+".json")).open("x") as f:
        json.dump(record,f)
        print(Path(f.name).name,record,flush=True)


if __name__=="__main__":
    try:
        base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-comparison") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

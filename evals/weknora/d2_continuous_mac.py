"""Re-open all continuous intervals through the signed package. Read only, no UI claims."""
from collections import Counter
import json
import os
from pathlib import Path
import time
import traceback
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from pressure_guard import TrialGuard


def verify(root,base,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_reading import ensure
    from catalog.models import RevisionPage
    import compilation_status as panel
    import continuous_desk as view
    import research_desk as desk

    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,panel,view,view.links,view.review,view.review.cn,view.review.cr,view.clauses,
                view.cm,view.focus,view.quotation_scope)),"package")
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
    elapsed = []
    cache = {}
    ledger,plans,_,_,audit = view.receipts()
    manifest = view.read("discourse-1/chapter-catalog.json",view.MANIFEST)["editions"]
    pick = list(ledger["editions"])
    rest = [k for k in manifest if k not in pick]

    def fetch(mode,editions,user=admin,**kw):
        check()
        request = dict(op="researchDesk",section="continuous",discourse=True,
                       editions=editions,view=mode,query="")
        started = time.monotonic()
        result = desk.serve(user,dict(request,**kw))
        elapsed.append(round((time.monotonic()-started)*1000))
        size = len(json.dumps(result).encode())
        stats["max_bytes"] = max(stats["max_bytes"],size)
        ensure(size < 7_990_000 and not result["hits"],"too_large")
        blocks = result["blocks"]
        ensure(len(blocks)==len({b["id"] for b in blocks}),"duplicate")
        for b in blocks:
            check()
            ensure(b["proofs"] and len(b["proofs"])==len({p["key"] for p in b["proofs"]}),"proofs")
            for p in b["proofs"]:
                ensure(p["edition"] in editions,"scope")
                s = manifest[p["edition"]]["source"]
                u = urlsplit(p["url"])
                ensure(u.scheme=="https" and u.hostname=="books.winstonmo.com" and
                       u.path=="/reader/"+s["asset"] and
                       parse_qs(u.query)=={"page":[str(p["page"])],"revision":[s["rev"]]},"url")
                key = (s["rev"],p["page"])
                if key not in cache:
                    cache[key] = RevisionPage.objects.get(document_revision_id=key[0],page_number=key[1]).text
                ensure(0 <= p["start"] < p["end"] <= len(cache[key]) and
                       cache[key][p["start"]:p["end"]]==p["exact"],"original")
                stats["pieces"] += 1
        check()
        return result

    def denied(mode,editions,user=admin,**kw):
        try:
            fetch(mode,editions,user,**kw)
        except (ValueError,PermissionError):
            check()
            stats["denied"] += 1
        else:
            raise ValueError("unexpected_access")

    denied("lines",pick[:1],reader)
    denied("bad",pick[:1])
    denied("notes",pick[:1],decision=True)
    denied("notes",pick[:1],query="*"*501)
    denied("lines",pick[:3])
    denied("quotes",[pick[0]]*2)
    denied("lines",rest[:1])
    denied("links",["invalid"])
    with patch.object(view,"AUDIT","0"*64):
        denied("lines",pick[:1])
    allowed = view.allowed
    before = allowed(admin,manifest,pick[:1])
    with patch.object(view,"allowed",side_effect=[before,(before[0],{})]):
        denied("lines",pick[:1])
    for mode in view.VIEWS:
        shelf = fetch(mode,[])
        ensure(len(shelf["shelf"])==(58 if mode=="links" else 4) and not shelf["blocks"],"selection")
    ensure(not fetch("links",rest[:2])["blocks"],"no_origin")

    for i,ed in enumerate(pick,1):
        detail = ledger["editions"][ed]
        saved = plans["books"][str(detail["index"])]
        for mode in view.VIEWS:
            result = fetch(mode,[ed])
            count = len(result["blocks"])
            stats[mode] += count
            if mode=="lines":
                ensure(count==saved["stats"]["lines"],"line_count")
                joins = [v for v in result["blocks"] if len(v["proofs"])>1]
                stats["cross"] += len(joins)
                if joins:
                    item = joins[0]
                    q = item["proofs"][0]["exact"][-4:]+item["proofs"][1]["exact"][:4]
                    narrowed = fetch(mode,[ed],query=q)
                    ensure(item["id"] in {b["id"] for b in narrowed["blocks"]},"physical_join")
            if mode=="notes":
                stats["reviewed_by_model"]+=sum(v.get("checked",False) for v in result["blocks"])
                stats["deferred"]+=sum(v["kind"]=="暂缓收录" for v in result["blocks"])
            if mode=="quotes":
                expected = audit["candidates"][ed]["marks"]
                ensure(count==expected["markers"]-expected["pairs"],"punctuation")
        current = desk.serve(admin,dict(op="researchDesk",section="atlas",discourse=True,
                                       editions=[ed],query="",gaps=False,routes=False))
        ensure(len(current["blocks"])==len(view.artifact(saved["atlas"])["runs"]),"atlas")
        print("checked",i,dict(stats),flush=True)
        time.sleep(.35)
    ensure(stats["reviewed_by_model"]==audit["holds"]["multiple_roles_need_clauses"] and
           stats["cross"]==audit["cross"].get("opened",0) and
           stats["lines"]==audit["counts"]["sentences"] and stats["deferred"]==sum(audit["holds"].values())
           and stats["notes"]==stats["deferred"]+audit["counts"]["candidates"]+
           audit["counts"]["detailed_candidates"],"missing")
    for ed in pick:
        timings = sorted(rest,key=lambda k:audit["targets"][k]["summary"].get("selected_across",0),reverse=True)
        result = fetch("links",[ed,timings[0]])
        for row in result["blocks"]:
            sides = {v["edition"] for v in row["proofs"]}
            if len(sides)==2:
                stats["two_books"]+=1
        if stats["two_books"]:
            break
    if audit["links"].get("selected_across"):
        ensure(stats["two_books"],"no_pair")
    check()
    ensure(panel.status(base)["reports"]["continuity"]["counts"]["visited"]==ledger["total"]["visited"],"status")
    output = dict(stamp=view.AUDIT,checks=dict(stats),calls=len(elapsed),max_ms=max(elapsed),
                  pages=len(cache),min_ms=min(elapsed),median_ms=sorted(elapsed)[len(elapsed)//2])
    with (base/("continuity-check-"+str(time.time_ns())+".json")).open("x") as f:
        json.dump(output,f)
        print(Path(f.name).name,output,flush=True)


if __name__=="__main__":
    try:
        base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-continuity") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

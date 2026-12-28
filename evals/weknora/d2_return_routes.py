"""Check signed route projections and dependent blocks. Read only, no transcript or private prompts."""
from collections import Counter
from pathlib import Path
import json
import os
import time
import traceback

from pressure_guard import TrialGuard


def run(root,base,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure, digest, authorized_volume
    from catalog.services.academic_links import ResearchLinks
    from catalog.services.academic_wiki import page_link
    from catalog.services.retrieval import chapter_routes as cr
    import compilation_status as panel
    import chapter_catalog as catalog
    import research_desk as desk

    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,catalog,cr,panel,cr.cm)),"package")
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
    def fetch(user,selected,query="",**kwargs):
        check()
        req = dict(op="researchDesk",discourse=True,section="atlas",query=query,editions=selected,routes=True)
        res = desk.serve(user,dict(req,**kwargs))
        check()
        ensure(res["stamp"]==catalog.MANIFEST and not res["hits"],"stamp")
        return res
    receipts = catalog.read("discourse-1/chapter-catalog.json",catalog.MANIFEST)["editions"]
    menu = fetch(admin,[])
    ids = [r["id"] for r in menu["shelf"]]
    ensure(len(ids)==len(set(ids))==58 and set(ids)==receipts.keys() and not menu["blocks"],"scope")
    for user,selected,opts in [(reader,[],{}),(admin,ids[:3],{}),(admin,ids[:1],dict(gaps=True)),
                              (admin,["bad"],{}),(admin,[],dict(routes="yes"))]:
        try:
            fetch(user,selected,**opts)
        except (ValueError,PermissionError):
            stats["rejected"]+=1
        else:
            raise ValueError("unexpected_grant")
    stamps = {}
    times = []
    for i,ed in enumerate(ids,1):
        started = time.monotonic()
        blocks = fetch(admin,[ed])["blocks"]
        times.append(round((time.monotonic()-started)*1000))
        stats["editions"]+=1
        stats["chapters"]+=len(blocks)
        if blocks:
            stamps[ed]=[digest(b) for b in blocks]
            stats["with_routes"]+=1
            receipt = receipts[ed]
            src = receipt["source"]
            statuses,allowed = catalog.allowed(admin,receipts,[ed])
            book = authorized_volume(allowed[ed],statuses,check)
            plan = book.plan(check,780)
            outline = cr.cm.intervals(book,plan,catalog.artifact(*receipt["segmentation"]),check)
            outline["pointers"] = list(cr.cm.pointers(book,outline,check))
            ensure(digest(outline)==receipt["atlas"],"atlas")
            notes = cr.notebook(book,outline,check)
            ensure(len(notes.notes)==sum(len(b["proofs"])-1 for b in blocks),"links")
            nodes = notes.graph.nodes
            ensure(len(nodes)==2*len(notes.notes) and
                   len(set(notes.notes.values()))==len(notes.notes),"leads")
            exported = notes.markdown(list(notes.notes))
            ensure(all("^"+v in exported for v in notes.notes.values()),"anchors")
            stats["exports"]+=len(notes.notes)
            for k in notes.proofs:
                check()
                after = ResearchLinks(list(nodes.values()),notes.proofs,withdrawn=[k])
                affected = notes.graph.affected([k])
                ensure(affected and set(after.nodes)==set(nodes)-affected,"withdrawal")
                stats["withdrawals"]+=1
            refs = [p for b in blocks for p in b["proofs"]]
            expected = {}
            probe = ""
            for b in blocks:
                head,*sources = b["proofs"]
                ensure(head["role"]=="目标章题" and head["key"]==b["id"] and sources,"head")
                parents = {row["id"]:row for row in notes.graph.backlinks(b["id"])
                           if row.get("target")==b["id"]}
                ensure({notes.notes[k] for k in parents}=={p["key"] for p in sources},"direction")
                run, = [r for r in outline["runs"] if r["title"] and r["title"]["id"]==b["id"]]
                first,last = run["start"][0],run["end"][0]
                for row in parents.values():
                    marker, = notes.proofs[row["source"]]["segments"]
                    n = marker["page_number"]
                    stats["references"]+=1
                    stats["distant"]+=int(abs(n-first)>=10)
                    stats["before_title"]+=int(n<first)
                    stats["after_end"]+=int(n>last)
                intervals = {}
                for n in range(first,last+1):
                    low = head["end"] if n==first else 0
                    high = run["end"][1] if n==last else len(book.pages[n-1].text)
                    text = book.pages[n-1].text[low:high]
                    intervals[n] = text
                    if not probe and len(text.strip())>=12:
                        probe = text.strip()[:12]
                expected[b["id"]]=intervals
            if probe:
                # Corpus-derived control for a literal in the body. No semantic score.
                filtered = fetch(admin,[ed],probe)["blocks"]
                wanted = {k:[n for n,s in pages.items() if probe in s] for k,pages in expected.items()}
                ensure(filtered and {b["id"] for b in filtered}=={k for k,v in wanted.items() if v},"scope")
                for b in filtered:
                    occurrences = [r for r in b["proofs"] if r["role"]=="目标区间的原词"]
                    ensure([r["page"] for r in occurrences]==wanted[b["id"]] and
                           all(probe in r["exact"] for r in occurrences),"literal")
                    refs.extend(occurrences)
                    stats["control_pages"]+=len(occurrences)
                stats["control_queries"]+=1
            pages = {n:(t,h) for n,t,h in RevisionPage.objects.filter(document_revision_id=src["rev"],
                      page_number__in={r["page"] for r in refs}).values_list("page_number","text","content_hash")}
            for p in refs:
                text,checksum = pages[p["page"]]
                ensure(p["edition"]==ed and digest(text)==checksum and
                       text[p["start"]:p["end"]]==p["exact"] and
                       p["url"]==page_link(dict(asset=src["asset"],rev=src["rev"],
                                           segments=[dict(page_number=p["page"])])),"changed_source")
                stats["excerpts"]+=1
            del book
        if not i%4:
            time.sleep(.35)
        if not i%10:
            print("versions",i,"references",stats["references"],flush=True)
    ensure(stats["references"]==stats["exports"]==169,"missing_reference")
    pair = list(stamps)[:2]
    ensure(len(pair)==2,"pair")
    together = fetch(admin,pair)["blocks"]
    ensure(sorted(digest(b) for b in together)==sorted(k for ed in pair for k in stamps[ed]),"two_book")
    check()
    times.sort()
    receipt = dict(atlas=catalog.MANIFEST,app=root.parent.parent.parent.name,summary=dict(stats),
                   two=len(together),p50=times[28],p95=times[55],maximum=times[-1],control=digest(stamps))
    print(json.dumps(receipt),flush=True)
    with (base/("route-check-"+str(time.time_ns())+".json")).open("x") as f:
        json.dump(receipt,f)
        print(Path(f.name).name,flush=True)


if __name__=="__main__":
    try:
        base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"chapter-routes") as m:
            run(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-8:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

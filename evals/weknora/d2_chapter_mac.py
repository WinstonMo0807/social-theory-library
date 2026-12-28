"""Verify the signed candidate against current, read-only revision pages. No session writes."""
import os
from pathlib import Path
import traceback
import time
from time import monotonic

from pressure_guard import TrialGuard


def verify(root, base, monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_reading import authorized_volume, digest, ensure
    from catalog.services.academic_wiki import page_link
    from catalog.models import RevisionPage
    import compilation_status as panel
    import chapter_desk as view
    import research_desk as desk
    import discourse_desk

    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,view,panel,view.cm,view.cg,view.cg.notes,view.cg.rv,view.cg.clause_review,
                view.cg.rv.cr,discourse_desk)), "package")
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
    times = []
    def fetch(user, **updates):
        request = dict(op="researchDesk",discourse=True,section="chapter",query="",editions=[])
        request.update(updates)
        check()
        start = monotonic()
        result = desk.serve(user,request)
        times.append(round((monotonic()-start)*1000))
        check()
        return result
    page = fetch(admin)
    item, = page["shelf"]
    rows = page["blocks"]
    ensure(page["stamp"]==view.SEAL and len(rows)==len({r["id"] for r in rows})==8, "blocks")
    manifest = view.read("discourse-1/chapter-review.json",view.SEAL)
    book = authorized_volume(manifest["source"],view.access_for(view.citation_reader(admin)),check)
    plan = book.plan(check,780)
    graph, proofs, labels, drafts, reviews = view.recover(book,plan,manifest,check)
    count = 0
    pages = {}
    for r in rows:
        check()
        ensure(len(r["proofs"])==len({p["key"] for p in r["proofs"]}), "duplicate")
        for p in r["proofs"]:
            ref = proofs[p["key"]]
            seg, = ref["segments"]
            n = seg["page_number"]
            if n not in pages:
                pages[n] = RevisionPage.objects.get(document_revision_id=ref["rev"],page_number=n)
            raw = pages[n]
            ensure(raw.content_hash==digest(raw.text) and raw.text[seg["start"]:seg["end"]]==p["exact"]
                   and digest(p["exact"])==seg["content_hash"] and page_link(ref)==p["url"]
                   and p["edition"]==ref["edition"] and p["page"]==n, "source")
            count+=1
    ensure([p["key"] for r in rows[3:] for p in r["proofs"] if p["role"].startswith("句段")] ==
           [v["ref"]["id"] for slots in labels.values() for v in slots], "omitted_source")
    ensure(sum("意见分歧" in p["voice"] for r in rows for p in r["proofs"])==26,"lost_conflicts")
    q = rows[-1]["proofs"][-1]["exact"].strip()[:5]
    expected = [r for r in rows if any(q in p["exact"] for p in r["proofs"])]
    ensure(q and fetch(admin,query=q,editions=[item["id"]])["blocks"]==expected,"search")
    rejected = 0
    for user,params in [(reader,{}),(admin,dict(editions=["other"])),(admin,dict(query="x"*501)),
                        (admin,dict(editions=[item["id"]]*2)), (admin,dict(publish=True))]:
        try:
            fetch(user,**params)
        except (ValueError,PermissionError):
            rejected+=1
    ensure(rejected==5,"unexpected_grant")
    ensure(len(fetch(admin,section="voices")["blocks"])==31,"legacy")
    print("candidate",len(rows),"groups",count,"links",len(pages),"pages",rejected,"denials",
          times,"ms",len(expected),"matches",flush=True)
    import chapter_catalog as catalog
    ensure(Path(catalog.__file__).resolve().is_relative_to(root),"catalog_not_bundled")
    report = view.read("discourse-1/chapter-catalog.json",catalog.MANIFEST)
    ensure(panel.status(base)["reports"]["chapter"]["counts"]==report["counts"],"stale_counts")
    selector = fetch(admin,section="atlas")
    ids = [r["id"] for r in selector["shelf"]]
    ensure(not selector["blocks"] and len(ids)==len(set(ids))==58 and
           set(ids)==report["editions"].keys(),"selection")
    found = {}
    first = len(times)
    for j,ed in enumerate(ids,1):
        check()
        result = fetch(admin,section="atlas",editions=[ed])
        blocks = result["blocks"]
        info = report["editions"][ed]
        ensure(result["stamp"]==catalog.MANIFEST and len(blocks)==info["runs"],"lost headings")
        found[ed] = [b["id"] for b in blocks]
        src = info["source"]
        index = {n:t for n,t in RevisionPage.objects.filter(document_revision_id=src["rev"],
                 page_number__in=[b["proofs"][0]["page"] for b in blocks]).values_list("page_number","text")}
        for b in blocks:
            p, = b["proofs"]
            ensure(p["edition"]==ed and p["exact"] in index[p["page"]] and
                   p["url"]==page_link(dict(asset=src["asset"],rev=src["rev"],
                    segments=[dict(page_number=p["page"])])),"unverified page")
        if not j%4:
            time.sleep(.3)
        if not j%10:
            print("editions",j,flush=True)
    ms = sorted(times[first:])
    pair = [item["id"],next(i for i in ids if i!=item["id"])]
    two = fetch(admin,section="atlas",editions=pair)["blocks"]
    ensure({b["id"] for b in two}==set(found[pair[0]]+found[pair[1]]) and
           len(two)==sum(len(found[k]) for k in pair),"scope")
    filtered = fetch(admin,section="atlas",editions=pair,query="第一章")["blocks"]
    ensure(filtered and all(b in two and ("第一章" in b["title"] or
           "第一章" in b["proofs"][0]["exact"]) for b in filtered),"wrong_filter")
    rejects = 0
    for user,opts in [(reader,{}),(admin,dict(editions=ids[:3])),(admin,dict(editions=[ids[0]]*2)),
                      (admin,dict(editions=["outside"])),(admin,dict(save=True))]:
        try:
            fetch(user,section="atlas",**opts)
        except (ValueError,PermissionError):
            rejects+=1
    ensure(rejects==5 and sum(map(len,found.values()))==1654,"catalog")
    print("verified",len(found),"books",sum(map(len,found.values())),"heads",
          len(two),"pair",len(filtered),"filter",rejects,"denials",ms[28],ms[55],ms[-1],"p50,p95,max ms")
    mapped = view.read("discourse-1/chapter-gaps.json",catalog.GAPS)
    expected = {ed:[p["n"] for p in view.artifact(k,s)["rows"] if not p["control"]]
                for ed,k,s in mapped["entries"]}
    all_gaps = fetch(admin,section="atlas",gaps=True)
    ensure(all_gaps["stamp"]==catalog.GAPS and not all_gaps["blocks"],"gap_default")
    ordered = list(expected)+[ed for ed in ids if ed not in expected]
    count,urgent,text,started = 0,0,0,len(times)
    for j in range(0,len(ordered),2):
        check()
        segment = ordered[j:j+2]
        seen = {ed:[] for ed in segment}
        pending = fetch(admin,section="atlas",gaps=True,editions=segment)
        for r in pending["blocks"]:
            p, = r["proofs"]
            ed = p["edition"]
            src = report["editions"][ed]["source"]
            ensure(not p["exact"] and p["url"]==page_link(dict(asset=src["asset"],rev=src["rev"],
                   segments=[dict(page_number=p["page"])])), "gap_location")
            seen[ed].append(p["page"])
            urgent += r["kind"]=="优先看图"
            text += r["kind"]=="先核文字层"
            count+=1
        ensure(all(sorted(v)==expected.get(ed,[]) for ed,v in seen.items()),"page_mismatch")
        if j%8==6:
            time.sleep(.3)
    batch = sorted(times[started:])
    page37, = fetch(admin,section="atlas",gaps=True,editions=[item["id"]],query="37")["blocks"]
    ensure(page37["proofs"][0]["page"]==37 and "另一渲染器" in page37["text"]
           and (count,urgent,text)==(216,66,7),"missing_page")
    print("page checks",count,urgent,text,len(batch),"pairs",batch[14],batch[27],batch[-1],"p50,p95,max ms")


if __name__=="__main__":
    try:
        base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-chapter") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

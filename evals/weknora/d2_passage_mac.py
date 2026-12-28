"""Read all matched quotations from the signed app resources, without a live UI login."""
from collections import Counter
import json
import os
from pathlib import Path
import time
import traceback
from urllib.parse import urlsplit,parse_qs
from unittest.mock import patch

from pressure_guard import TrialGuard


def verify(root,base,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.services.academic_reading import digest,ensure
    from catalog.models import RevisionPage
    import passage_desk as view
    import research_desk as desk
    import compilation_status as panel
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root) for m in
               (desk,panel,view,view.rp,view.origin,view.review)),"package")
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0]=="on","read_only")

    def check():
        monitor.check()
        if panel.request(base)!="release":
            raise InterruptedError("operator")

    active=get_user_model().objects.filter(is_active=True)
    reader=active.get(username="stl-test-reader")
    admin=active.get(username="stl-test-admin")
    report=view.load_report()
    selection=view.read("reporting-1/selection.json",view.SELECTION)
    manifest=view.read("discourse-1/chapter-catalog.json",view.MANIFEST)["editions"]
    editions=sorted(report["entries"])
    trials=view.read("reporting-1/readings.json",view.READINGS)
    times=[]
    counts=Counter()

    def fetch(eds,user=admin,**kw):
        check()
        params = dict(op="researchDesk",section="continuous",discourse=True,
                      view="passages",editions=eds,query="",speaker="",sampled=False)
        start=time.monotonic()
        result=desk.serve(user,dict(params,**kw))
        times.append(round((time.monotonic()-start)*1000))
        check()
        size=len(json.dumps(result).encode())
        counts["max_bytes"]=max(counts["max_bytes"],size)
        blocks=result["blocks"]
        ensure(size<7_990_000 and len(blocks)<=view.LIMIT and not result["hits"],"size")
        pages={}
        for b in blocks:
            check()
            refs=b["proofs"]
            ensure(refs and len({p["key"] for p in refs})==len(refs),"proofs")
            for p in refs:
                ed=p["edition"]
                ensure(ed in (eds or editions),"wrong_edition")
                source=manifest[ed]["source"]
                url=urlsplit(p["url"])
                ensure(url.scheme=="https" and url.hostname=="books.winstonmo.com" and
                       url.path=="/reader/"+source["asset"] and
                       parse_qs(url.query)=={"page":[str(p["page"])],"revision":[source["rev"]]},"page_url")
                k=(source["rev"],p["page"])
                if k not in pages:
                    page=RevisionPage.objects.get(document_revision_id=k[0],page_number=k[1])
                    ensure(page.content_hash==digest(page.text),"page_hash")
                    pages[k]=page.text
                ensure(0<=p["start"]<p["end"]<=len(pages[k]) and
                       pages[k][p["start"]:p["end"]]==p["exact"],"wrong_position")
                counts["pieces"]+=1
        return result

    def denied(eds,user=admin,**kwargs):
        try:
            fetch(eds,user,**kwargs)
        except (PermissionError,ValueError):
            check()
            counts["denied"]+=1
        else:
            raise ValueError("allowed")

    first=editions[:1]
    denied(first,reader)
    denied(first,confirm=True)
    denied(first,sampled=1)
    denied(first,query="x"*501)
    denied(first,speaker="x"*101)
    denied(first*2)
    denied(["unavailable"])
    denied(editions[:3])
    denied(first,cursor=[1,first[0],"stale"])
    with patch.object(view,"REPORTS","0"*64):
        denied(first)
    allowed=view.allowed
    before=allowed(admin,manifest,first)
    with patch.object(view,"allowed",side_effect=[before,(before[0],{})]):
        denied(first)
    empty=fetch([])
    ensure(not empty["blocks"] and len(empty["shelf"])==58,"empty")

    def walk(eds,**kw):
        keys=set()
        cursor=None
        while True:
            result=fetch(eds,cursor=cursor,**kw)
            for block in result["blocks"]:
                ensure(block["id"] not in keys,"repeat")
                keys.add(block["id"])
                yield block
            c=result.get("cursor")
            if c is None:
                return
            ensure(len(result["blocks"])==view.LIMIT,"lost_cursor")
            cursor=[c["ordinal"],c["edition"],c["stamp"]]
            if not counts["tested_cursor"]:
                denied(eds,cursor=cursor,query="different")
                counts["tested_cursor"]+=1
            check()

    by_id={}
    quoted={}
    phrase=None
    sample_ids=set()
    for i,ed in enumerate(editions,1):
        check()
        ref=report["entries"][ed]
        items=view.artifact(*ref["receipt"])["reports"]
        ensure(not set(by_id).intersection(r["id"] for r in items),"duplicate")
        by_id.update({v["id"]:ed for v in items})
        expected=selection["books"][ed][0]
        sample_ids.add(expected)
        actual=[]
        for block in walk([ed]):
            actual.append(block["id"])
            proofs=block["proofs"]
            parts=[p["exact"] for p in proofs if p["role"]=="引文范围"]
            quoted[block["id"]]="".join(parts)[1:-1]
            counts["joined"]+=int(len(parts)>1)
            counts["quotes"]+=1
            ensure(("机器抽查" in block["text"])==(block["id"]==expected),"sample")
            if len(parts)>1 and not counts["tested_cross"] and parts[0].strip() and parts[1].strip():
                phrase=parts[0][-5:]+parts[1][:5]
                hits=list(walk([ed],query=phrase))
                ensure(block["id"] in {b["id"] for b in hits},"cross_page")
                counts["tested_cross"]+=1
            speakers=[p for p in proofs if p["role"].endswith("称谓或代词")]
            if speakers and not counts["tested_name"]:
                term=speakers[0]["exact"]
                hits=list(walk([ed],speaker=term))
                ensure(block["id"] in {b["id"] for b in hits},"named")
                counts["tested_name"]+=1
        ensure(actual==[r["id"] for r in items],"coverage")
        if not i%4:
            print("through",i,counts["quotes"],flush=True)
            time.sleep(.4)
    ensure(counts["joined"]==report["counts"]["joined"] and counts["tested_cross"] and counts["tested_name"],
           "missing")
    test_eds=editions[:2]
    ensure({b["id"] for b in walk(test_eds)}=={k for k,v in by_id.items() if v in test_eds},"two_books")
    sampled={b["id"] for b in walk([],sampled=True)}
    ensure(sampled==sample_ids and len(sampled)==trials["stats"]["books"]==58,"all_editions")
    if hasattr(view,"BACKLINKS"):
        import proof_desk
        from catalog.services.retrieval import report_backlinks
        ensure(all(Path(m.__file__).resolve().is_relative_to(root) for m in (proof_desk,report_backlinks)),
               "foreign_bridge")
        # Independently filter the already checked single-volume results.
        ensure(phrase and phrase.strip(),"cross_query")
        started=time.monotonic()
        real={b["id"] for b in walk([],query=phrase)}
        counts["phrase_ms"]=round(1000*(time.monotonic()-started))
        ensure(real and real=={k for k,v in quoted.items() if phrase.strip() in v},"whole_shelf")
        counts["phrase_matches"]=len(real)
        denied([],reader,linked=True)
        denied([],sampled=True,linked=True)
        denied([],linked=1)
        with patch.object(view,"BACKLINKS","0"*64):
            denied([],linked=True)
        plan=view.read("reporting-1/backlinks.json",view.BACKLINKS)
        active=[ed for ed in editions if plan["books"][ed]["edges"]]
        wanted={p["parents"][1] for k in active for p in plan["books"][k]["edges"]}
        expected={rid for rid in by_id if digest([view.rp.VERSION,rid,"wiki"]) in wanted}
        start=time.monotonic()
        matches=list(walk([],linked=True))
        counts["related_ms"]=round(1000*(time.monotonic()-start))
        counts["related_quotes"]=len(matches)
        counts["related_notes"]=sum(b["text"].count("草稿 ") for b in matches)
        counts["need_context"]=sum(b["text"].count("语境未含完整引语") for b in matches)
        ensure(expected=={b["id"] for b in matches} and len(expected)==plan["stats"]["cited_ranges"]
               and counts["related_notes"]==plan["stats"]["matches"]
               and counts["need_context"]==plan["stats"]["incomplete"],"missing_overlap")
        for b in matches:
            labels={p["role"] for p in b["proofs"] if p["role"].startswith("草稿 ")}
            ensure(len(labels)==2*b["text"].count("草稿 "),"missing_draft")
        ensure({b["id"] for b in walk(active[:2],linked=True)}==
               {k for k in expected if by_id[k] in active[:2]},"limited_books")
        ensure(not list(walk([next(ed for ed in editions if ed not in active)],linked=True)),"other_book")
        ensure({b["id"] for b in walk([],linked=True,query=phrase)}==real & expected,"linked_filter")
        with patch.object(proof_desk,"current_source_locators",return_value={}):
            ensure(not list(walk(active[:1],linked=True)),"stale_anchor")
        ensure(list(walk(active[:1],linked=True)),"live_again")
    # Regression for the older 538 sentence receipts in this app.
    for ed,record in report["pilot"].items():
        rows=desk.serve(admin,dict(
            op="researchDesk",section="continuous",discourse=True,view="lines",editions=[ed],query=""))
        check()
        data=rows["blocks"]
        ensure(len(data)==record["counts"]["lines"] and
               sum("此句开头在配对符号内" in b["text"] for b in data)==record["counts"]["bounded"]
               and not any("句首可能仍在引语中" in b["text"] for b in data),"reopened")
        counts["reopened"]+=len(data)
    check()
    stats=dict(version=view.REPORTS,readings=view.READINGS,checks=dict(counts),calls=len(times),
               p50=sorted(times)[(len(times)-1)//2],p95=sorted(times)[(len(times)*95-1)//100],maximum=max(times))
    with (base/("passage-check-"+str(time.time_ns())+".json")).open("x") as f:
        json.dump(stats,f)
        print(Path(f.name).name,stats,flush=True)


if __name__=="__main__":
    try:
        base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-report-passages") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

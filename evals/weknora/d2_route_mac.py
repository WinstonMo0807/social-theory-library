"""Exercise the candidate's live private source lookup. Never write evaluation decisions."""
from collections import Counter,defaultdict
from hashlib import sha256
from pathlib import Path
from time import monotonic,time_ns
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import json
import os
import traceback

from pressure_guard import TrialGuard


def exercise(monitor,base,root):
    from readonly import g
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure,digest
    from catalog.services.retrieval import route_search, route_documents
    from d2_desk_decode import decode
    import research_desk as desk
    import route_desk as ui
    import compilation_status as console
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in (ui,route_search,route_documents,desk)), "outside")
    with connection.cursor() as c:
        c.execute("SHOW transaction_read_only")
        ensure(c.fetchone()[0]=="on","database")
    people=get_user_model().objects.filter(is_active=True)
    admin,reader=(people.get(username="stl-test-"+role) for role in ("admin","reader"))
    def check():
        monitor.check()
        if console.request(base)!="release":
            raise InterruptedError
    check()
    status=ui.artifact(ui.CATALOGUE)
    manifest=ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    access, books=ui.allowed(admin,manifest,[])
    ensure(len(books)==58 and status["identity"]["generation"]==str(g.pk),"scope")
    counts=Counter()
    times=defaultdict(list)
    request=dict(op="researchDesk",discourse=True,section="continuous",view="sequence",mode="route_search")
    def deny(actor,**kw):
        check()
        try:
            desk.serve(actor,dict(request,**kw))
        except (PermissionError,ValueError):
            counts["refused"]+=1
            return
        raise ValueError("unexpected_access")
    def run(eds,q):
        check()
        requested=set(eds or books)
        before=monotonic()
        read=ui.authorized_volume
        def guard(item,*args,**kwargs):
            ensure(item["edition"] in requested,"scope")
            return read(item,*args,**kwargs)
        with patch.object(ui,"authorized_volume",side_effect=guard):
            data=desk.serve(admin,dict(request,editions=eds,query=q))
        times[str(len(eds)) if q else "empty"].append(round(1000*(monotonic()-before)))
        decode(data)
        ensure({item["id"] for item in data["shelf"]}==books.keys() and
               len(data["blocks"])<=6 and not data["cursor"], "limit")
        counts.update(decoded=1,blocks=len(data["blocks"]))
        for row in data["blocks"]:
            check()
            role="改动附近 · 旧 " if request["mode"]=="adopted_changes" else "问题匹配原文"
            ensure(row["proofs"] and row["proofs"][0]["role"].startswith(role) and
                   "statement" not in row and "score" not in row,"unmasked")
            for ref in row["proofs"]:
                ed=ref["edition"]
                ensure(ed in requested,"unselected")
                item=books[ed]
                url=urlsplit(ref["url"])
                n=ref["page"]
                ensure(url.hostname=="books.winstonmo.com" and url.scheme=="https" and
                       url.path=="/reader/"+item["asset"] and
                       parse_qs(url.query)==dict(page=[str(n)],revision=[item["rev"]]),"link")
                page=RevisionPage.objects.get(document_revision_id=item["rev"],page_number=n)
                a,b=ref["start"],ref["end"]
                ensure(0<=a<b<=len(page.text) and page.content_hash==digest(page.text)
                       and page.text[a:b]==ref["exact"],"wrong_quote")
                counts["segments"]+=1
        return data["blocks"]

    eds=list(books)
    deny(reader,editions=[],query="方法")
    for selection in ([eds[0]]*2,eds[:3],["unavailable"]):
        deny(admin,editions=selection,query="原文")
    deny(admin,editions=[],decision={},query="方法")
    deny(admin,editions=[],cursor=[0,eds[0],"stale"],query="方法")
    deny(admin,editions=[],query="查"*501)
    deny(reader,mode="route_impact",editions=[],query="原文")
    deny(admin,mode="route_impact",editions=eds[:3],query="原文")
    deny(admin,mode="route_impact",editions=[],query="术语",decision={})
    ensure(not run([],""),"empty")
    samples={}
    for dst in eds:
        check()
        data=ui.artifact(*status["entries"][dst])
        for r in data["paths"]:
            src=r["origin_edition"]
            pos=data["positions"][r["end"]]
            if src!=dst and src not in samples and len(pos["words"])>=8:
                samples[src]=(dst,pos["proof"])
    ensure(samples,"no_link")
    for src,(dst,proof) in samples.items():
        check()
        book=ui.authorized_volume(books[dst],access,check,raw_only=True)
        text="".join(book.verify(proof))
        # Exact source probes test dispatch and page fidelity, not question relevance.
        query=text[:150].strip().lstrip('“"')
        ensure(len(route_search.tokens(query))>=2,"probe")
        pair=run([src,dst],query)
        ensure(pair,"no_pair")
        counts["pairs"]+=1
        counts["cross"]+=int(any({part["edition"] for part in b["proofs"]}=={src,dst} for b in pair))
        single=run([dst],query)
        all_books=run([],query)
        ensure(all_books,"no_global_result")
        request["mode"]="route_impact"
        for chosen,expected in (([src,dst],pair),([dst],single),([],all_books)):
            preview=run(chosen,query)
            ensure([r["proofs"] for r in expected]==[r["proofs"] for r in preview] and
                   all(r["kind"].startswith("引据撤回预查") and "保留原书出处" in r["text"]
                       and "项工作稿" in r["text"] for r in preview),"wrong_preview")
            counts.update(previews=1,affected_blocks=len(preview))
        request["mode"]="route_search"
    ensure(not run([src,dst],'“'+query+'”'),"literal")
    with patch.object(ui,"current",return_value=({"checkpoint":"stale"},None,None,None,None)):
        deny(admin,editions=[src,dst],query=query)
    ensure(counts["cross"] and counts["segments"],"no_live_source")
    request["mode"]="adopted_changes"
    deny(reader,editions=[],query="")
    deny(admin,editions=[],query="",decision={})
    deny(admin,editions=[],query="0")
    deny(admin,editions=[],query="9"*50)
    changes=run([],"")
    ensure(len(changes)==2 and sum("需人工处理" in r["text"] for r in changes)==1
           and all("现行发布任务已完成" in r["text"] and "缺少独立页面快照" in r["text"] for r in changes),
           "cannot_reproduce_history")
    corrected=[r["proofs"][0]["edition"] for r in changes]
    ensure(len(set(corrected))==2 and run(corrected,"")==changes,"two_editions")
    for row,ed in zip(changes,corrected,strict=True):
        import re
        from catalog.models import PageTextRevision
        from catalog.services.retrieval import citation_changes
        n=row["proofs"][0]["page"]
        record=PageTextRevision.objects.get(applied_asset_id=books[ed]["asset"],page_index=n,
                                            confirmed=True,review_only=False,applied_at__isnull=False)
        edits=citation_changes.changes(record.original_text,record.text)
        expected=citation_changes.samples(edits,record.text)
        ensure("逐字对齐" in row["text"] and 1<=len(expected)<=3,"comparison")
        for ref,(change,a,b) in zip(row["proofs"],expected,strict=True):
            offsets=list(map(int,re.findall(r"[0-9]+",ref["role"])))
            ensure(offsets==[*change.before,*change.after] and ref["page"]==n and
                   ref["start"]==a and ref["end"]==b and a<=offsets[2]<=offsets[3]<=b and
                   record.original_text[offsets[0]:offsets[1]]!=record.text[offsets[2]:offsets[3]],
                   "missing_changed_context")
            counts.update(edit_contexts=1)
        ensure(run([ed],str(row["proofs"][0]["page"]))==[row],"page")
        ensure(run([ed],row["title"])==[row],"title")
    ensure(not run([next(k for k in books if k not in corrected)],""),"unrelated")
    counts.update(histories=len(changes),history_views=7)
    return dict(catalogue=ui.CATALOGUE, counts=dict(counts), ms=dict(times),
                checker=sha256(Path(__file__).read_bytes()).hexdigest(),bundle=root.parents[2].name)


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"reading-routes-mac") as monitor:
            result=exercise(monitor,base,Path(os.environ["ST"]).resolve())
            path=base/("reading-routes-mac-"+str(time_ns())+".json")
            payload=json.dumps(result,sort_keys=True).encode()
            with path.open("xb") as out:
                out.write(payload)
            print(path.name,sha256(payload).hexdigest(),result,flush=True)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

"""Walk the new reading paths from the signed Mac bundle, not from the development imports."""
import json
import os
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import traceback

from pressure_guard import TrialGuard


def verify(root,base,monitor):
    from readonly import g
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure,digest
    import inquiry_desk as inquiry
    import sequence_desk as view
    import research_desk as desk
    import compilation_status as panel

    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in
        (view,desk,view.logic,view.logic.seq,view.chapter_questions,inquiry,inquiry.iq,panel)), "package")
    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0]=="on","readonly")
    def check():
        monitor.check()
        if panel.request(base)!="release":
            raise InterruptedError

    check()
    active=get_user_model().objects.filter(is_active=True)
    admin=active.get(username="stl-test-admin")
    reader=active.get(username="stl-test-reader")
    inputs=view.load()
    index,spec,roles,study,results=inputs
    manifest=view.read("discourse-1/chapter-catalog.json",view.MANIFEST)["editions"]
    eds=[entry["edition"] for entry in study["books"].values()]
    stats,latency=Counter(),[]
    def fetch(selected,mode="inquiries",user=admin,**kw):
        check()
        req=dict(op="researchDesk",discourse=True,view="sequence",section="continuous",
                 editions=selected,query="",mode=mode)
        begin=time.monotonic()
        result=desk.serve(user,dict(req,**kw))
        latency.append(round(1000*(time.monotonic()-begin)))
        check()
        ensure(len(result["blocks"])<=view.LIMITS[mode] and not result["hits"],"size")
        ensure({b["id"] for b in result["shelf"]}==set(eds),"editions")
        verify_parts(selected,result["blocks"])
        return result

    def verify_parts(selected,blocks):
        pages={}
        for row in blocks:
            check()
            proofs=row["proofs"]
            ensure(proofs and len({p["key"] for p in proofs})==len(proofs),"keys")
            for p in proofs:
                ed=p["edition"]
                ensure(ed in selected,"book")
                ensure(p["key"]==digest([p["reference"],p["segment"],p["role"]]),"wrong_reference")
                src=manifest[ed]["source"]
                uri=urlsplit(p["url"])
                ensure(uri.scheme=="https" and uri.hostname=="books.winstonmo.com" and
                       uri.path=="/reader/"+src["asset"] and
                       parse_qs(uri.query)==dict(page=[str(p["page"])],revision=[src["rev"]]),"link")
                k=src["rev"],p["page"]
                if k not in pages:
                    page=RevisionPage.objects.get(document_revision_id=k[0],page_number=k[1])
                    ensure(page.content_hash==digest(page.text),"checksum")
                    pages[k]=page.text
                ensure(0<=p["start"]<p["end"]<=len(pages[k]) and
                       pages[k][p["start"]:p["end"]]==p["exact"],"selection")
                stats["proofs"]+=1

    def deny(*args,**kwargs):
        try:
            fetch(*args,**kwargs)
        except (ValueError,PermissionError):
            check()
            stats["denied"]+=1
        else:
            raise ValueError("allowed")

    answers = view.read("inquiry-2/answers.json",inquiry.RESULTS)
    audit = view.read("inquiry-2/audit.json",inquiry.REVIEW)
    book_slots = {data["edition"]:slot for slot,data in study["books"].items()}
    eds.sort(key=lambda e:-len(answers["books"][book_slots[e]]))
    one=eds[:1]
    deny(one,user=reader)
    deny(eds[:3])
    deny(one*2)
    deny(one,mode="unrecognized")
    deny(one,query="x"*501)
    deny(one,confirm=True)
    deny(one,cursor=[0,one[0],"bad"])
    deny([next(k for k in manifest if k not in eds)])
    with patch.object(view,"RESULTS","0"*64):
        deny(one)
    for key in ["REVIEW","PLAN","RESULTS"]:
        with patch.object(inquiry,key,"0"*64):
            deny(one)
    allowed=view.allowed
    before=allowed(admin,manifest,one)
    with patch.object(view,"allowed",side_effect=[before,(before[0],{})]):
        deny(one)
    ensure(not fetch([])["blocks"],"implicit_read")
    cursor=fetch(one)["cursor"]
    ensure(cursor,"expected_cursor")
    old_cursor=[cursor["ordinal"],cursor["edition"],cursor["stamp"]]
    deny(one,mode="pairs",cursor=old_cursor)
    deny(one,query="change",cursor=old_cursor)
    deny(eds[:2],cursor=old_cursor)
    def walk(books,mode,query=""):
        seen=set()
        cursor=None
        while True:
            page=fetch(books,mode,cursor=cursor,query=query)
            for item in page["blocks"]:
                ensure(item["id"] not in seen,"duplicate")
                seen.add(item["id"])
                yield item
            p=page.get("cursor")
            if not p:
                break
            ensure(len(page["blocks"])==view.LIMITS[mode],"short_page")
            cursor=[p["ordinal"],p["edition"],p["stamp"]]
            time.sleep(.15)

    singles={}
    for ed in eds:
        check()
        rows=list(walk([ed],"inquiries"))
        expected=[r[0] for r in answers["books"][book_slots[ed]]]
        ensure([b["id"] for b in rows]==expected,"different_order")
        singles[ed]=rows
        tested_break=False
        for b in rows:
            ensure(b["text"].startswith("机器拟问") and "不用于正式检索" in b["kind"],"unlabeled")
            stats.update(questions=1,held=int("暂缓连线" in b["text"]),
                         backlinks=int("共用原句" in b["text"] or "同一分句还见" in b["text"]),
                         linked=int("本次待核释义" in b["text"]))
            if not tested_break:
                for left,right in zip(b["proofs"],b["proofs"][1:]):
                    if (left["reference"]!=right["reference"] and left["role"]==right["role"]
                            and right["page"]==left["page"]+1):
                        stats.update(unrelated_boundaries=1)
                        # A shared display label is not evidence that these pages form a single quote.
                        query=(left["exact"][-12:]+right["exact"][:12]).strip()
                        groups={}
                        for p in b["proofs"]:
                            group=p["reference"],p["role"]
                            groups[group]=groups.get(group,"")+p["exact"]
                        if query and query not in b["text"] and not any(query in t for t in groups.values()):
                            ensure(b["id"] not in {x["id"] for x in walk([ed],"inquiries",query)},"false_join")
                            stats.update(denied_splice=1)
                    if (left["reference"]==right["reference"] and left["role"]==right["role"]
                            and left["segment"]+1==right["segment"] and right["page"]==left["page"]+1
                            and left["exact"].strip() and right["exact"].strip()):
                        query=(left["exact"][-12:]+right["exact"][:12]).strip()
                        if not query or any(query in part["exact"] for part in b["proofs"]):
                            continue
                        ensure(b["id"] in {x["id"] for x in walk([ed],"inquiries",query)},"cross_filter")
                        stats.update(cross_filters=1)
                        tested_break=True
                        break
        q=rows[0]["text"].splitlines()[0].removeprefix("机器拟问 · ").strip()
        ensure(q and rows[0]["id"] in {b["id"] for b in walk([ed],"inquiries",q)},"query")
    ensure(stats["questions"]==33 and stats["held"]==audit["stats"]["held"] and
           stats["linked"]==audit["stats"]["candidate"],"graph")
    both=eds[:2][::-1]
    combined=list(walk(both,"inquiries"))
    ensure(combined==[b for e in sorted(both) for b in singles[e]],"two_edition_union")
    stats.update(double=len(combined))
    check()
    size=len(latency)
    receipt=dict(audit=inquiry.REVIEW,counts=dict(stats),calls=size,
                 p50=sorted(latency)[(size-1)//2],p95=sorted(latency)[(size*95-1)//100],maximum=max(latency))
    with (base/("inquiry-check-"+str(time.time_ns())+".json")).open("x") as f:
        json.dump(receipt,f)
        print(Path(f.name).name,receipt,flush=True)


if __name__=="__main__":
    try:
        base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-chapter-inquiry") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

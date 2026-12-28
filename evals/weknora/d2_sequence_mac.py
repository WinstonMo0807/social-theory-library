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
    from catalog.services.retrieval import report_margin
    import sequence_desk as view
    import research_desk as desk
    import passage_desk as old
    import proof_desk
    import compilation_status as panel

    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in
        (view,desk,view.logic,view.logic.seq,view.chapter_questions,report_margin,old,proof_desk,panel)), "package")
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
    def fetch(selected,mode="lines",user=admin,**kw):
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

    decisions=set()
    before_all=allowed(admin,manifest,[])
    for entry in study["books"].values():
        ed=entry["edition"]
        rows=list(walk([ed],"lines"))
        ensure(len(rows)==entry["lines"],"missing_lines")
        originals={b["id"]:"".join(p["exact"] for p in b["proofs"]) for b in rows}
        needle=next(v.strip()[:12] for v in originals.values() if len(v.strip())>=15)
        ensure({b["id"] for b in walk([ed],"lines",needle)}=={k for k,v in originals.items() if needle in v},
               "wrong_filter")
        limits={b["id"] for b in walk([ed],"limits")}
        ensure(limits<=originals.keys(),"unseen_line")
        pairs={b["id"] for b in walk([ed],"pairs")}
        selected={b["id"] for b in walk([ed],"decisions")}
        ensure(selected==entry["selected"].keys() and selected<=pairs,"bad_decisions")
        held=list(walk([ed],"questions"))
        if held:
            prompt=next(t for t in held[0]["text"].splitlines() if t.startswith("机器拟问 · ")).removeprefix("机器拟问 · ").strip()
            ensure(prompt and held[0]["id"] in {b["id"] for b in walk([ed],"questions",prompt)},"question")
        volume=view.authorized_volume(before_all[1][ed],before_all[0],check)
        _,_,_,_,notes=view.replay(volume,inputs,check)
        def current_notes(*off):
            return view.chapter_questions.notebook(volume,list(notes.values()),off)
        linked=current_notes()
        ensure({b["id"] for b in held}==linked.notes.keys(),"missing_note")
        for note in notes.values():
            md=linked.markdown([note["id"]])
            ensure("^"+linked.notes[note["id"]] in md and "机器拟问" in md,"link")
            for uid in [note["input"],note["answer"],*(v["ref"]["id"] for v in note["evidence"])]:
                check()
                ensure(note["id"] not in current_notes(uid).notes,"lost_dependency")
                stats["withdrawals"]+=1
        ensure(linked.dependency_map()==current_notes().dependency_map(),"restored")
        stats.update(questions=len(held))
        stats.update(lines=len(rows),limits=len(limits),pairs=len(pairs),decisions=len(selected))
        if ed in eds[:2]:
            decisions.update(selected)
        print("through",stats["lines"],stats["pairs"],flush=True)
    ensure({b["id"] for b in walk(eds[:2],"decisions")}==decisions,"two_books")
    ensure(allowed(admin,manifest,[])==before_all,"scope")
    ensure(all(stats[k]==study["counts"][v] for k,v in
               [("pairs","pairs"),("decisions","selected"),("lines","lines")]),"missing")
    check()
    req=dict(op="researchDesk",discourse=True,section="continuous",view="passages",editions=[],linked=True)
    matches=desk.serve(admin,req)["blocks"]
    verify_parts(set(manifest),matches)
    missing=[p for b in matches for p in b["proofs"] if p["role"].startswith("补读 ")]
    check()
    stats.update(supplements=len(missing),omitted=sum(len(p["exact"]) for p in missing),
                 warnings=sum(b["text"].count("直引号跨页") for b in matches))
    expected=old.read("reporting-1/margins.json",MARGIN)["stats"]
    ensure((stats["supplements"],stats["omitted"],stats["warnings"])==
           (expected["parts"],expected["omitted"],expected["straight"]), "missing_margin")
    with patch.object(proof_desk,"current_source_locators",return_value={}):
        ensure(not desk.serve(admin,req)["blocks"],"stale_anchor")
    check()
    size=len(latency)
    receipt=dict(roles=view.ROLES,results=view.RESULTS,margins=MARGIN,counts=dict(stats),calls=size,
                 p50=sorted(latency)[(size-1)//2],p95=sorted(latency)[(size*95-1)//100],maximum=max(latency))
    with (base/("sequence-check-"+str(time.time_ns())+".json")).open("x") as f:
        json.dump(receipt,f)
        print(Path(f.name).name,receipt,flush=True)


if __name__=="__main__":
    try:
        MARGIN=os.environ["MARGIN"]
        base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
        with TrialGuard(base,"mac-chapter-sequence") as m:
            verify(Path(os.environ["ST"]).resolve(),base,m)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

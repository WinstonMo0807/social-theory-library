"""Check the real signed private desk payload, including rejected scopes and stale cursors."""
from collections import Counter
from pathlib import Path
from time import monotonic, sleep, time_ns
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
import json
import os
import traceback

from pressure_guard import TrialGuard


def verify(base,root,monitor):
    from readonly import g
    from d2_desk_decode import decode
    from django.contrib.auth import get_user_model
    from django.db import connection
    import chapter_catalog as catalog
    import compilation_status as panel
    import voice_scope_desk as view
    import research_desk as desk
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import digest, ensure

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0]=="on","database")
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and all(
           Path(m.__file__).resolve().is_relative_to(root) for m in
           (view,view.scope,view.continuation,catalog,desk,panel)),"bundle")

    def check():
        monitor.check()
        if panel.request(base)!="release":
            raise InterruptedError

    check()
    people=get_user_model().objects.filter(is_active=True)
    admin=people.get(username="stl-test-admin")
    reader=people.get(username="stl-test-reader")
    raw=dict(op="researchDesk",discourse=True,section="turns",category="continued",query="")
    catalogues=view.continuation_index(view.load()[0])["books"]
    manifest=catalog.read("discourse-1/chapter-catalog.json",catalog.MANIFEST)["editions"]
    auth=view.authorized_volume
    metrics,durations=Counter(),[]

    def deny(selected,user=admin,**kw):
        check()
        try:
            desk.serve(user,dict(raw,editions=selected,**kw))
        except (PermissionError,ValueError):
            metrics.update(rejected=1)
            return
        raise AssertionError

    with patch.object(view,"authorized_volume",side_effect=AssertionError):
        shell=desk.serve(admin,dict(raw,editions=[]))
        decode(shell)
        eds=[v["id"] for v in shell["shelf"]]
        ensure(set(eds)==catalogues.keys() and len(eds)==58 and not shell["blocks"],"shelf")
        deny(eds[:1],reader)
        deny(eds[:3])
        deny(eds[:1]*2)
        deny(["unknown"])
        deny(eds[:1],confirm=True)
        with patch.object(view,"CONTINUED","0"*64):
            deny(eds[:1])

    def inspect(selected,**kw):
        check()
        opened=[]
        def load(item,*args):
            ensure(item["edition"] in selected,"out_of_scope")
            opened.append(item["edition"])
            return auth(item,*args)
        t=monotonic()
        with patch.object(view,"authorized_volume",side_effect=load):
            result=desk.serve(admin,dict(raw,editions=selected,**kw))
        ms=round(1000*(monotonic()-t))
        if not kw and len(selected)==1:
            durations.append(ms)
        decode(result)
        ensure(set(opened)<=set(selected) and opened==sorted(set(opened)) and opened,"wrong_book")
        metrics.update(decoded=1)
        pages={}
        for row in result["blocks"]:
            check()
            ed,={p["edition"] for p in row["proofs"]}
            ensure(ed in selected and "归属待核" in row["text"],"scope")
            fields={}
            src=manifest[ed]["source"]
            for p in row["proofs"]:
                n=p["page"]
                if (ed,n) not in pages:
                    page=RevisionPage.objects.get(document_revision_id=src["rev"],page_number=n)
                    ensure(page.content_hash==digest(page.text),"checksum")
                    pages[ed,n]=page.text
                url=urlsplit(p["url"])
                ensure(url.scheme=="https" and url.hostname=="books.winstonmo.com" and
                       url.path=="/reader/"+src["asset"] and
                       parse_qs(url.query)==dict(page=[str(n)],revision=[src["rev"]]),"link")
                ensure(0<=p["start"]<p["end"]<=len(pages[ed,n]) and
                       pages[ed,n][p["start"]:p["end"]]==p["exact"],"literal")
                fields.setdefault(p["role"],[]).append(p)
                metrics.update(pieces=1)
            phrase=fields["跨句引语"]
            ensure(("跨度异常" in row["text"])==(len(phrase)>20),"long")
            if kw.get("category")=="continued_actor":
                ensure("主语片段" in fields and "不按姓名" not in row["text"],"actor")
            if kw.get("category")=="continued_condition":
                ensure("引号内限定提示" in fields,"condition")
            body="".join(p["exact"] for p in phrase)
            speaker="".join(p["exact"] for p in fields.get("主语片段",[]))
            ensure(kw.get("query","") in body[1:-1] and (not kw.get("speaker") or speaker==kw["speaker"]),"query")
            for name,sign in [("引号前的原文",-1),("引号后的原文",1)]:
                for part in fields.get(name,[]):
                    ensure((part["page"],part["end"])<=(phrase[0]["page"],phrase[0]["start"]) if sign<0
                           else (part["page"],part["start"])>=(phrase[-1]["page"],phrase[-1]["end"]),"mixed")
            metrics.update(blocks=1,cross=int(len(phrase)>1))
        return result

    ids=lambda reply:[v["id"] for v in reply["blocks"]]
    pages={}
    next_page=False
    matched=False
    for i,ed in enumerate(eds,1):
        result=inspect([ed])
        count=catalogues[ed]["counts"].get("saved",0)
        ensure(len(ids(result))==min(count,view.LIMIT) and bool(result["cursor"])==(count>view.LIMIT),"missing")
        pages[ed]=ids(result)
        metrics.update(books=1)
        if not next_page and result["cursor"]:
            p=result["cursor"]
            cursor=[p["ordinal"],p["edition"],p["stamp"]]
            other=inspect([ed],cursor=cursor)
            ensure(not set(ids(other)).intersection(ids(result)) and ids(other),"cursor")
            deny([ed],category="all",cursor=cursor)
            deny([ed],query="changed",cursor=cursor)
            next_page=True
        counts=catalogues[ed]["counts"]
        if counts.get("condition") and metrics["conditions"]<10:
            bounded=inspect([ed],category="continued_condition")
            ensure(len(ids(bounded))==min(view.LIMIT,counts["condition"]),"condition")
            metrics.update(conditions=1)
        if counts.get("actor"):
            focused=inspect([ed],category="continued_actor")
            ensure(len(ids(focused))==min(view.LIMIT,counts["actor"]),"actor")
            metrics.update(actor_editions=1,actors=len(ids(focused)))
            for block in focused["blocks"]:
                if matched:
                    break
                actor="".join(p["exact"] for p in block["proofs"] if p["role"]=="主语片段")
                if not actor or "不按姓名" in block["text"]:
                    continue
                word="".join(p["exact"] for p in block["proofs"] if p["role"]=="跨句引语")[1:-1][-20:].strip()
                if not word:
                    continue
                ensure(block["id"] in ids(inspect([ed],speaker=actor,query=word)),"lost")
                ensure(not ids(inspect([ed],speaker=actor+"∎",query=word)),"crossed")
                matched=True
                break
        if not i%4:
            print("through",i,metrics["blocks"],flush=True)
            sleep(.1)
    ordered=sorted([e for e in eds if pages[e]],key=lambda k:len(pages[k]))
    sample=sorted(ordered[:2])
    ensure(len(sample)==2 and ids(inspect(sample[::-1]))==(pages[sample[0]]+pages[sample[1]])[:view.LIMIT],"two")
    current=view.current_operator
    with patch.object(view,"current_operator",side_effect=[current(admin),PermissionError()]):
        deny(sample[:1])
    check()
    durations.sort()
    receipt=dict(manifest=view.CONTINUED,counts=dict(metrics),pagination=next_page,paired_filter=matched,
                 first_ms=dict(p50=durations[28],p95=durations[55],maximum=durations[-1]))
    with (base/("continuation-mac-"+str(time_ns())+".json")).open("x") as f:
        json.dump(receipt,f)
        print(Path(f.name).name,receipt,flush=True)


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"continuation-mac") as guard:
            verify(base,Path(os.environ["ST"]).resolve(),guard)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

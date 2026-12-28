"""Read the signed Mac bundle's speech view with current roles and original revision pages."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import os
import traceback
from time import monotonic, sleep, time_ns
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from pressure_guard import TrialGuard


def verify(base, root, monitor):
    from readonly import g
    from d2_desk_decode import decode
    from django.contrib.auth import get_user_model
    from django.db import connection
    import chapter_catalog as catalog
    import compilation_status as panel
    import voice_scope_desk as window
    import research_desk as desk
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import digest, ensure

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0] == "on", "database")
    ensure(root.name == "Resources" and root.parent.parent.suffix == ".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in
        (window, catalog, desk, panel, window.scope, window.scope.intro, window.scope.reports)), "bundle")

    def check():
        monitor.check()
        if panel.request(base) != "release":
            raise InterruptedError

    check()
    people = get_user_model().objects.filter(is_active=True)
    admin = people.get(username="stl-test-admin")
    reader = people.get(username="stl-test-reader")
    raw = dict(op="researchDesk", discourse=True, section="turns", category="all", query="")
    manifest = catalog.read("discourse-1/chapter-catalog.json", catalog.MANIFEST)["editions"]
    table,forms,_ = window.load()
    index=table["books"]
    metrics,durations = Counter(),[]
    authorize = window.authorized_volume

    def deny(eds, actor=admin, **kw):
        check()
        try:
            desk.serve(actor, dict(raw, editions=eds, **kw))
        except (ValueError,PermissionError):
            metrics.update(rejected=1)
        else:
            raise AssertionError

    with patch.object(window,"authorized_volume",side_effect=AssertionError):
        start = desk.serve(admin,dict(raw,editions=[]))
        decode(start)
        ensure(not start["blocks"],"unbounded")
        eds = [b["id"] for b in start["shelf"]]
        ensure(len(set(eds))==len(eds)==58,"shelf")
        deny(eds[:1],reader)
        deny(eds[:3])
        deny(eds[:1]*2)
        deny(eds[:1],category="displaced")
        deny(eds[:1],query="x"*501)
        deny(eds[:1],view="sequence")
        deny(["unlisted"])
        with patch.object(window,"CATALOG","0"*64):
            deny(eds[:1])

        deny(eds[:1],speaker="a"*101)
        deny(eds[:1],speaker=4)
        deny(eds[:1],confirm=True)

    def inspect(selected, **kw):
        check()
        opened = []
        def load(item,*args):
            ensure(item["edition"] in selected,"out_of_scope")
            opened.append(item["edition"])
            return authorize(item,*args)
        before = monotonic()
        with patch.object(window,"authorized_volume",side_effect=load):
            result = desk.serve(admin,dict(raw,editions=selected,**kw))
        ms = round(1000*(monotonic()-before))
        decode(result)
        metrics.update(decoded=1)
        ensure(opened==sorted(selected),"scope")
        if not kw:
            durations.append(ms)
        pages = {}
        for block in result["blocks"]:
            check()
            ed, = {p["edition"] for p in block["proofs"]}
            ensure(ed in selected,"scope")
            src = manifest[ed]["source"]
            refs = defaultdict(list)
            for p in block["proofs"]:
                n = p["page"]
                if (ed,n) not in pages:
                    check()
                    page = RevisionPage.objects.get(document_revision_id=src["rev"],page_number=n)
                    ensure(page.content_hash==digest(page.text),"checksum")
                    pages[ed,n] = page.text
                url = urlsplit(p["url"])
                ensure(url.scheme=="https" and url.hostname=="books.winstonmo.com" and
                       url.path=="/reader/"+src["asset"] and
                       parse_qs(url.query)==dict(page=[str(n)],revision=[src["rev"]]),"link")
                a,b = p["start"],p["end"]
                ensure(0<=a<b<=len(pages[ed,n]) and pages[ed,n][a:b]==p["exact"],"literal")
                refs[p["role"]].append(p["exact"])
                metrics.update(proofs=1)
            words="".join(refs["所述内容"])
            actor="".join(refs["主语片段"])
            sentence="".join(refs["完整原句"])
            ensure(words and words in sentence and kw.get("query","") in words and
                   (not kw.get("speaker") or actor==kw["speaker"]),"filter_changed")
            ensure(all("".join(v) in sentence for v in refs.values()),"unrelated")
            ensure("归属待核" in block["text"],"unmarked")
            metrics.update(blocks=1,joined=int(len(refs["完整原句"])>1))
        return result

    first = None
    for n,ed in enumerate(eds,1):
        result = inspect([ed])
        count = index[ed]["counts"].get("all",0)
        ensure(len(result["blocks"])==min(count,window.LIMIT) and
               bool(result["cursor"])==(count>window.LIMIT),"missing")
        metrics.update(books=1,first_page=len(result["blocks"]),total=count)
        counts=index[ed]["counts"]
        focused=counts.get("name",0)+counts.get("role",0)
        panel_result=inspect([ed],category="focus")
        ensure(len(panel_result["blocks"])==min(focused,window.LIMIT) and
               bool(panel_result["cursor"])==(focused>window.LIMIT),"focus")
        ensure(all("可能主语" not in b["text"] and "未提取出主语" not in b["text"]
                   for b in panel_result["blocks"]),"weak_subject")
        metrics.update(focused=focused)
        if result["cursor"] and first is None:
            first = (ed,result)
        if not n%4:
            print("through",n,metrics["first_page"],flush=True)
            sleep(.2)
    ed,result = first
    cur = result["cursor"]
    cursor = [cur[k] for k in ("ordinal","edition","stamp")]
    second = inspect([ed],cursor=cursor)
    ids = lambda d: [b["id"] for b in d["blocks"]]
    rows = window.artifact(*index[ed]["table"])["rows"]
    ensure(ids(result)+ids(second)==[k for r in rows for k in r[-1]][:2*window.LIMIT],"pagination")
    for opt in (dict(category="reply"),dict(speaker="x"),dict(query="x"),dict(cursor=[*cursor[:2],"stale"])):
        deny([ed],**dict({"cursor":cursor},**opt))
    deny([ed,next(e for e in eds if e!=ed)],cursor=cursor)
    ptr = index[ed]["table"][0]
    with patch.object(window,"artifact",side_effect=lambda s,*a:
                      dict(catalog.artifact(s,*a),snapshot="stale") if s==ptr else catalog.artifact(s,*a)):
        deny([ed])
    current = window.current_operator
    with patch.object(window,"current_operator",side_effect=[current(admin),PermissionError()]):
        deny([ed])
    for group in sorted(window.scope.CATEGORIES-{"all"}):
        chosen = next(e for e in eds if index[e]["counts"].get(group))
        page=inspect([chosen],category=group)
        ensure(len(page["blocks"])==min(window.LIMIT,index[chosen]["counts"][group]),"filter")
        metrics.update(categories=1)
        if group in ("name","role"):
            block=page["blocks"][0]
            def text(label):
                return "".join(v["exact"] for v in block["proofs"] if v["role"]==label)
            actor=text("主语片段")
            query=text("所述内容")[:24].strip()
            ensure(actor and query and block["id"] in ids(inspect([chosen],category=group,
                    speaker=actor,query=query)),"missing_conjunction")
            ensure(not inspect([chosen],speaker=actor+"∎",query=query)["blocks"],"crossed")
            metrics.update(combinations=1)
    few=sorted(e for e in eds if 1<=index[e]["counts"].get("name",0)<=window.LIMIT//2)[:2]
    ensure(len(few)==2,"two")
    single=[item for e in few for item in ids(inspect([e],category="name"))]
    union=inspect(few[::-1],category="name")
    ensure(ids(union)==single,"mismatched")
    metrics.update(two=len(single))
    check()
    durations.sort()
    size = len(durations)
    receipt = dict(locations=window.CATALOG,counts=dict(metrics),
                   first_ms=dict(p50=durations[(size-1)//2],p95=durations[(95*size-1)//100],maximum=durations[-1]))
    with (base/("voice-scope-mac-"+str(time_ns())+".json")).open("x") as f:
        json.dump(receipt,f)
        print(Path(f.name).name,receipt,flush=True)


if __name__=="__main__":
    base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"voice-scope-mac") as guard:
            verify(base,Path(os.environ["ST"]).resolve(),guard)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

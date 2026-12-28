"""Read the signed Mac bundle's transition view with current roles and original revision pages."""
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
    from django.contrib.auth import get_user_model
    from django.db import connection
    import chapter_catalog as catalog
    import compilation_status as panel
    import transition_desk as window
    import research_desk as desk
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import digest, ensure

    with connection.cursor() as c:
        c.execute("show transaction_read_only")
        ensure(c.fetchone()[0] == "on", "database")
    ensure(root.name == "Resources" and root.parent.parent.suffix == ".app" and all(
        Path(m.__file__).resolve().is_relative_to(root) for m in
        (window, catalog, desk, panel, window.ev, window.nav, window.nav.at)), "bundle")

    def check():
        monitor.check()
        if panel.request(base) != "release":
            raise InterruptedError

    check()
    people = get_user_model().objects.filter(is_active=True)
    admin = people.get(username="stl-test-admin")
    reader = people.get(username="stl-test-reader")
    raw = dict(op="researchDesk", discourse=True, section="transitions", category="all", query="")
    manifest = catalog.read("discourse-1/chapter-catalog.json", catalog.MANIFEST)["editions"]
    index,samples = window.inputs()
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
        with patch.object(window,"PLAN","0"*64):
            deny(eds[:1])

    reviewed = set()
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
            sentences = ["".join(refs[s+" · 原句"]) for s in "甲乙"]
            ensure(all(sentences) and any(kw.get("query","") in t for t in sentences),"wrong_filter")
            category = kw.get("category","all")
            kind = window.nav.at.marker(sentences[1])
            ensure(kind and category in {"all","review",kind},"wrong_marker")
            machine = ed in samples and samples[ed][0]["pair"]==block["id"]
            ensure(machine==("机器说明" in block["text"] or "暂不连线" in block["text"]
                             or "机器提出" in block["text"]),"control")
            if category=="review":
                ensure(machine,"not_original")
                reviewed.add(ed)
            metrics.update(blocks=1,joins=int(any(len(refs[s+" · 原句"])>1 for s in "甲乙")))
        return result

    first = None
    for n,ed in enumerate(eds,1):
        result = inspect([ed])
        count = index[ed]["count"]
        ensure(len(result["blocks"])==min(count,window.LIMIT) and
               bool(result["cursor"])==(count>window.LIMIT),"missing")
        metrics.update(books=1,first_page=len(result["blocks"]),total=count)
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
    rows = window.artifact(index[ed]["digest"])["records"]
    ensure(ids(result)+ids(second)==[r[0] for r in rows[:2*window.LIMIT]],"pagination")
    for opt in (dict(category="example"),dict(query="x"),dict(cursor=[*cursor[:2],"stale"])):
        deny([ed],**dict({"cursor":cursor},**opt))
    deny([ed,next(e for e in eds if e!=ed)],cursor=cursor)
    locator = index[ed]["digest"]
    with patch.object(window,"artifact",side_effect=lambda s,*a:
                      dict(catalog.artifact(s),snapshot="stale") if s==locator else catalog.artifact(s,*a)):
        deny([ed])
    actor = window.current_operator
    with patch.object(window,"current_operator",side_effect=[actor(admin),PermissionError()]):
        deny([ed])
    for group in window.NAMES:
        chosen = next(e for e in eds if index[e]["grouped"].get(group))
        blocks = inspect([chosen],category=group)["blocks"]
        ensure(bool(blocks),"filter")
        if group=="example":
            word = blocks[0]["proofs"][0]["exact"][:5].strip()
            ensure(word and inspect([chosen],category=group,query=word)["blocks"],"word")
    for e in samples:
        blocks = inspect([e],category="review")["blocks"]
        ensure(len(blocks)==1,"absent")
    both = list(samples)[:2]
    answers = inspect(both,category="review")
    ensure(ids(answers)==[samples[e][0]["pair"] for e in sorted(both)] and reviewed==samples.keys(),"pair")
    metrics.update(reviewed=len(reviewed),two=len(answers["blocks"]))
    check()
    durations.sort()
    size = len(durations)
    receipt = dict(locations=window.LOCATIONS,results=window.RESULTS,counts=dict(metrics),
                   first_ms=dict(p50=durations[(size-1)//2],p95=durations[(95*size-1)//100],maximum=durations[-1]))
    with (base/("transition-mac-"+str(time_ns())+".json")).open("x") as f:
        json.dump(receipt,f)
        print(Path(f.name).name,receipt,flush=True)


if __name__=="__main__":
    base = Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"transition-mac") as guard:
            verify(base,Path(os.environ["ST"]).resolve(),guard)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

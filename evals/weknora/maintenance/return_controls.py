"""Exercise original page return for mechanically selected boundaries. No study answers."""
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median
from time import monotonic, sleep
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs

from contexts import preflight, session
from contexts.batch_guard import BatchGuard
from maintenance import reading_windows as audit
from maintenance.reading_windows import require, fetch, shelf, volume, sha, key, locked
from scholar.edition_trial import StrictProbe

PROOF = "2e26b0438a863255b452bcb75aaa29a720284fc614a05f1ffeae61ea894cbeec"


def select(book, plan, queue, atlas, projection, check):
    """First available extant anchor per condition, with a fresh check of the reading proof."""
    from catalog.services.retrieval import reading_queue as rq
    from catalog.services.retrieval.sentence_windows import SentenceWindows
    engine = SentenceWindows(book,projection,check)
    positions = {r[0]:r for group in projection["groups"] for r in group["rows"]}
    targets = {}
    for run,entry in zip(atlas["runs"],queue["runs"],strict=True):
        check()
        lines = list(rq.cr.lines(book,plan,run,check))
        require(key([vars(r) for r in lines])==entry["route"],"reading_drift")
        for line in lines:
            proof = line.proof
            cover = engine.cover(proof)
            multi = len(proof["segments"])>1
            if len(cover.windows)==1 and not cover.restored:
                continue
            group = "page" if multi else ("spacing" if cover.restored else "within")
            if group in targets:
                continue
            for n, a, b, uid in cover.parts:
                if uid and book.pages[n-1].text[a:b].strip():
                    anchor = positions[uid][4]
                    targets[group] = (anchor,proof)
                    break
            if len(targets)==3:
                return targets
    return targets


def verify(user, item, access, ptr, idx, header, store, current, check):
    from catalog.services.retrieval import sentence_return as sr
    book,plan = volume(item,access,store,check,current)
    queue = fetch(store,idx["queue"])
    atlas = fetch(store,queue["atlas"])
    projection = store.get(ptr["key"])
    require(key(projection)==ptr["body"] and projection["info"]==header
            and queue["snapshot"]==idx["snapshot"]==book.snapshot,"plan_drift")
    controls = select(book,plan,queue,atlas,projection,check)
    if not controls:
        return dict(selected={},anchors=0,views=0,segments=0,ms=None)
    anchors = sorted({k for k,_ in controls.values()})
    current()
    start = monotonic()
    views = sr.read(user,item["edition"],anchors,atlas,queue,check)
    elapsed = round((monotonic()-start)*1000,2)
    require(set(anchors)==views.keys(),"missing_anchor")
    count = segments = 0
    for anchor,rows in views.items():
        for view in rows:
            require(view["status"]=="context_only" and view["requires_review"] is True
                    and view["anchor_id"]==anchor and
                    parse_qs(urlsplit(view["origin"]).query)["anchor"]==[anchor],"wrong_status")
            evidence = view["evidence"]
            exact = book.verify(evidence)
            count += 1
            for part,text,expected in zip(view["segments"],exact,evidence["segments"],strict=True):
                url = urlsplit(part["reader_url"])
                require(not url.scheme and not url.netloc and url.path=="/reader/"+item["asset"]
                        and parse_qs(url.query)==dict(page=[str(expected["page_number"])],revision=[item["rev"]])
                        and part["exact"]==text and expected.items()<=part.items(),"wrong_destination")
                segments += 1
    for anchor,proof in controls.values():
        require(sum(v["evidence"]==proof for v in views[anchor])==1,"missed_boundary")
    return dict(selected={name:1 for name in controls},anchors=len(anchors),
                views=count,segments=segments,ms=elapsed)


def run(check,store):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from readonly import g
    from d2_shelf_checks import bp
    from catalog.services import academic_reading
    from catalog.services.retrieval import reading_queue as rq,sentence_return as sr,sentence_windows as sw
    from books.shelf_session import scheduled_pause
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        require(cur.fetchone()==("on",),"not_readonly")
    proof = fetch(store,PROOF)
    require(len(proof["books"])==58 and proof["counts"]["lines"]==351208 and proof["protocol"]==
            key([audit.SHELF,bp.MANIFEST,*(sha(Path(m.__file__)) for m in
                (audit,sw,rq,rq.cr,academic_reading))]),"prior_shelf")
    def signature():
        return key([PROOF,sha(Path(__file__)),sha(Path(sr.__file__))])
    code = signature()
    manifest = locked(audit.FOLDER/"shelf.json",audit.SHELF)
    docs = fetch(store,bp.MANIFEST)
    items, access, refresh = shelf(check)
    user = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    def current():
        refresh()
        if scheduled_pause() or not preflight.continuity():
            raise InterruptedError("continuity")
        user.refresh_from_db(fields=["is_active"])
        actor,statuses,books = sr.live_scope(user,list(docs["books"]))
        require(actor==str(user.pk) and set(access)==set(statuses) and len(books)==58
                and user.is_active and signature()==code,"scope_drift")
    total = Counter()
    samples = []
    receipts = []
    for n,item in enumerate(items,1):
        current()
        ed = item["edition"]
        idx = manifest["index"][ed]
        header = bp.plans.snapshot(g,item)
        require(idx["ordinal"]==n,"ordinal")
        stamp = key([code,idx,header,str(user.pk)])
        row = store.get(stamp)
        if row is None:
            row = verify(user,item,access,docs["books"][ed],idx,header,store,current,check)
            current()
            require(header==bp.plans.snapshot(g,item),"source_changed")
            store.put(stamp,dict(row,seal=stamp))
            row = store.get(stamp)
        require(row["seal"]==stamp and row["anchors"]<=len(row["selected"])<=row["views"]
                and row["views"]<=row["segments"],"incomplete")
        receipts.append(key(row))
        total.update(row["selected"])
        total.update(anchors=row["anchors"],views=row["views"],segments=row["segments"])
        if row["ms"] is not None:
            samples.append(row["ms"])
        if not n%4 or n==58:
            print("through",n,len(samples),total["views"],flush=True)
            sleep(.4)
    current()
    require(len(receipts)==58 and samples,"no_cases")
    report=dict(counts=dict(total),books=len(samples),receipts=receipts,code=code,
                p50=median(samples),p95=sorted(samples)[ceil(.95*len(samples))-1])
    stamp = key(report)
    store.put(stamp,report)
    require(store.get(stamp)==report,"no_report")
    print("returns",stamp,report["counts"],report["books"],report["p50"],report["p95"],flush=True)


if __name__=="__main__":
    preflight.main(False)
    with patch.multiple(session,Probe=StrictProbe,TrialGuard=BatchGuard):
        session.safe(lambda:session.protected("sentence-return",False,run))

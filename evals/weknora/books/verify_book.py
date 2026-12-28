"""Serial read-only audit of chapter progress through the existing Mac request handler."""
from collections import Counter
from math import ceil
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from d2_work import BASE, desk

VERSION = "book-coverage-audit-1"


def verify(check,store):
    import chapter_catalog as ui
    import research_desk as desk_api
    import ordered_desk as ordered
    from django.contrib.auth import get_user_model
    from catalog.services.research import book_compilation as bc, compilation_receipts
    watch,budget = limited(store,check)
    items,_,_,_,preview,_,_,fresh = sources(watch)
    head,receipt = ordered.compilation(ordered.latest())
    stamp = head["checkpoint"]
    valid(preview==receipt["origin"]["preview"], "stale_source")
    users = get_user_model().objects.filter(is_active=True)
    admin = users.get(username="stl-test-admin")
    reader = users.get(username="stl-test-reader")
    raw = dict(op="researchDesk",discourse=True,section="atlas",query="#全书")
    ids = [item["edition"] for item in items]
    def stable():
        watch()
        fresh()
        valid(desk.last(BASE/bc.STATUS)==head,"moved")
    def call(eds, user=admin, **extra):
        watch()
        return desk_api.serve(user,dict(raw,editions=eds,**extra))
    def deny(eds, user=admin, **extra):
        try:
            call(eds,user,**extra)
        except (PermissionError,ValueError):
            return
        raise ValueError("wrongly_admitted")
    stable()
    opening = call([])
    valid(set(ids)=={v["id"] for v in opening["shelf"]} and not opening["blocks"],"shelf")
    deny(ids[:1],reader)
    deny(ids[:3])
    deny(ids[:1]*2)
    deny(ids[:1],decision={})
    files = [Path(__file__),Path(ui.__file__),Path(ordered.__file__),Path(desk_api.__file__),
             Path(compilation_receipts.__file__),Path(__file__).with_name("compile_book.py")]
    code = {p.name:sha(p) for p in files}
    identity = key([VERSION,code,stamp])
    real = ui.authorized_volume

    def one(ed):
        books = []
        def observe(item, statuses, guard, **kwargs):
            valid(item["edition"]==ed and not books, "unexpected_volume")
            def guarded_read():
                guard()
                watch()
            volume = real(item,statuses,guarded_read,**kwargs)
            books.append(volume)
            return volume
        start = monotonic()
        with patch.object(ui,"authorized_volume",side_effect=observe):
            result = call([ed])
        elapsed = round(1000*(monotonic()-start))
        watch()
        book, = books
        row = ordered.artifact(receipt["books"][ed])
        ledger = ordered.artifact(row["entry"]["ledger"])
        queue = ordered.artifact(row["queue"])
        atlas = ordered.artifact(queue["atlas"])
        blocks = result["blocks"]
        valid(result["stamp"]==stamp and len(blocks)==len(queue["runs"]) and
              len({b["id"] for b in blocks})==len(blocks), "desk_coverage")
        counts = Counter(books=1)
        bindings = row["entry"]["bindings"]
        done = {}
        for parent,a,b,_,_,_ in bindings:
            used = done.setdefault(parent,set())
            valid(used.isdisjoint(range(a,b)), "duplicate_sentence")
            used.update(range(a,b))
        for i,(job,block) in enumerate(zip(queue["runs"],blocks,strict=True)):
            watch()
            first, second = set(),set()
            for packet in job["packets"]:
                handle = packet["input"]
                if handle in ledger["replies"]:
                    span = range(packet["start"],packet["stop"])
                    first.update(span)
                    selected = done.pop(handle,set())
                    valid(selected<=set(span), "outside_packet")
                    second.update(selected)
            lines = job["counts"]["lines"]
            waiting = first-second
            counts.update(lines=lines, first=len(first),second=len(second),runs=1,
                          need_first=lines-len(first),need_second=len(waiting))
            valid(f'二读 {len(second)} / {lines} 句，已初判待二读 {len(waiting)} 句' in block["text"]
                  and f'连续原句已初判 {len(first)} / {lines}' in block["text"], "incorrect_count")
            proof = block["proofs"][0]
            title = atlas["runs"][i]["title"]
            if title:
                valid(proof["key"]==title["id"] and book.verify(title)==[proof["exact"]],"title_drift")
            for piece in block["proofs"]:
                valid(piece["edition"]==ed and piece["url"]==ui.page_link(
                    dict(asset=book.source["asset"],rev=book.source["rev"],
                         segments=[dict(page_number=piece["page"])])), "wrong_link")
                if "start" in piece:
                    valid(book.pages[piece["page"]-1].text[piece["start"]:piece["end"]]==piece["exact"],
                          "changed_excerpt")
                counts["anchors"] += 1
            supplied = [p for p in block["proofs"] if p["role"]=="下一处待二读"]
            if waiting:
                plan = book.plan(watch,780)
                seq = bc.rp.rq.reopen(book,plan,atlas,queue,i,queue["model"],watch)
                ref = seq[min(waiting)].proof
                expected = [(s["page_number"],s["start"],s["end"]) for s in ref["segments"]]
                valid(expected==[(p["page"],p["start"],p["end"]) for p in supplied],"wrong_next")
                counts["next_second"] += 1
            else:
                valid(not supplied,"spurious_next")
        valid(not done and f'全书 {counts["lines"]} 句' in result["message"],"missing_binding")
        return dict(edition=ed,counts=dict(counts),reply=key(result),elapsed_ms=elapsed)

    stats, times, proofs = Counter(),[],[]
    for number,ed in enumerate(ids,1):
        stable()
        code_key = key([identity,ed])
        evidence = store.step(VERSION,code_key,lambda:one(ed),stable)
        valid(evidence["edition"]==ed,"wrong_receipt")
        stats.update(evidence["counts"])
        times.append(evidence["elapsed_ms"])
        proofs.append([code_key,key(evidence)])
        if number%4==0 or number==len(ids):
            budget.measure(0,"catalog")
            print("books",number,"runs",stats["runs"],flush=True)
            sleep(.35)
    stable()
    valid(all(stats[k]==receipt["counts"][k] for k in ("lines","first","second","need_first","need_second")),
          "scope_loss")
    durations = sorted(times)
    report = dict(version=VERSION,checkpoint=stamp,code=code,counts=dict(stats),rejected=4,
                  p50_ms=durations[ceil(len(times)*.5)-1], p95_ms=durations[ceil(len(times)*.95)-1],
                  proofs=proofs, semantic_acceptance=None)
    uid = key(report)
    store.put(uid,report)
    valid(store.get(uid)==report,"missing_audit")
    print(uid,dict(stats),report["p50_ms"],report["p95_ms"],flush=True)


if __name__=="__main__":
    safe(lambda:guarded(VERSION,verify))

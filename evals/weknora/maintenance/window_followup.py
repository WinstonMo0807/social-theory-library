"""Independent controls and retrospective lookup for returned windows. No question text or votes."""
from collections import Counter,defaultdict
from pathlib import Path
from time import monotonic,sleep
from unittest.mock import patch

from books import verify_selection_readings as controls
from d2_four import summary
from d2_discourse_plan import key,sha,valid


def code():
    from catalog.services.research import window_readings as wr
    return [sha(Path(s)) for s in (__file__,controls.__file__,wr.__file__,wr.selections.__file__)]


def counts(full,fragments,uses,split,cross,earlier):
    # Count actual follow-ups separately from a rank containing an intact quotation.
    extra=fragments-full
    existing={u for pid in full for u in uses[pid]}
    new={u for pid in extra for u in uses[pid]}-existing
    return Counter(excerpts=len(extra),split=len(extra&split),cross=len(extra&cross),
                   questions=int(bool(extra)),first=int(bool(extra) and not full),
                   drafts=len(new),back_to_initial=len(extra&earlier))


def follow(check,items,graph,records,forms,measure,receipt):
    from catalog.services import academic_reading as ar
    from catalog.services.research import window_readings as wr
    engine=measure.engine
    view=engine.view
    reader=wr.WindowReadings(engine.user,engine.generation,view,graph,engine.check)
    valid(reader.groups==engine.groups and reader.authority==engine.authority,"different_readings")
    groups=defaultdict(set)
    split,cross=set(),set()
    targets=defaultdict(set)
    for pid in reader.by_excerpt:
        p=view.positions[pid]
        ref=p["proof"]
        groups[ref["edition"]].add(pid)
        if len({s["page_number"] for s in ref["segments"]})>1:
            cross.add(pid)
        if not p["whole"]:
            split.add(pid)
            # First existing window by the original coverage order. No ranking involved.
            targets[p["windows"][0]].add(pid)
    ranked={doc for r in records.values() for arm in r["arms"].values() for doc in arm}
    requested=ranked & view.documents.keys()
    queue=defaultdict(list)
    for doc in sorted(requested | targets.keys()):
        queue[view.documents[doc]["edition"]].append(doc)
    stats=Counter(editions=len(items),selected_editions=len(queue),known=len(split),
                  known_cross=len(split&cross),control_windows=len(targets),unique_final=len(ranked),
                  linked_windows=len(requested),both=len(requested & targets.keys()))
    found,hashes,latency={},[],[]
    for item in items:
        ed=item["edition"]
        if not queue.get(ed):
            continue
        check()
        book=ar.authorized_volume(item,reader.authority[0],engine.check,raw_only=True)
        postings=defaultdict(set)
        for pid in groups[ed]:
            ref=view.positions[pid]["proof"]
            book.verify(ref)
            for point in controls.points(ref):
                postings[point].add(pid)
        for start in range(0,len(queue[ed]),20):
            check()
            docs=queue[ed][start:start+20]
            source={doc:view.documents[doc] for doc in docs}
            before=key(source)
            read=wr.selections._read_pages
            seen=[]
            def measure_call(scope,access,numbers,guard):
                valid(scope==item and not seen,"different_request")
                seen.append(len(numbers))
                return read(scope,access,numbers,guard)
            begin=monotonic()
            with patch.object(wr.selections,"_read_pages",side_effect=measure_call):
                replies=reader.follow(item,source)
            latency.append(round((monotonic()-begin)*1000,3))
            valid(list(replies)==docs and key(source)==before and len(seen)==1,"moved_window")
            stats.update(batches=1,pages_requested=seen[0],book_pages_per_batch=len(book.pages))
            for doc,reply in replies.items():
                engine.check()
                address=source[doc]
                selection=book.evidence([(s["page_number"],s["start"],s["end"])
                                         for s in address["segments"]])
                valid(reply["mode"]=="source_followup" and reply["anchor"]==address["anchor"],
                      "wrong_return")
                matches=controls.verify(book,selection,reply,postings,view,graph,reader.groups,stats)
                wanted=targets.get(doc,set())
                valid(wanted<=matches and all(reply["matches"][pid]["relation"] in
                      ("partial","inside_excerpt") for pid in wanted),"missed_control")
                found[doc]=matches
                stats.update(recovered=len(wanted),recovered_cross=len(wanted&cross))
            hashes.append(key(replies))
            if len(hashes)%4==0:
                print("followed",len(found),flush=True)
                sleep(.25)
        del book,postings
    valid(found.keys()==(requested|targets.keys()) and stats["recovered"]==len(split)
          and stats["recovered_cross"]==len(split&cross),"incomplete_followup")
    actual=defaultdict(lambda:defaultdict(Counter))
    for q,r in records.items():
        check()
        form,initial=forms[q]
        for arm,ids in r["arms"].items():
            full=measure.visible(r["refs"],ids)
            pieces={pid for doc in ids for pid in found.get(doc,())}
            valid(full<=pieces,"lost_original")
            actual[form][arm].update(counts(full,pieces,measure.uses,split,cross,initial[arm]))
    measure.current()
    return dict(reference=receipt,stats=dict(stats),latency_ms=summary(latency),answers=key(hashes),
                supplemental={k:{a:dict(v) for a,v in rows.items()} for k,rows in actual.items()})

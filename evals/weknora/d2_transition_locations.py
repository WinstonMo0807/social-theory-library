"""Compile only the locations of previously counted transitions, one authorized edition at a time."""
from collections import Counter
from pathlib import Path
from time import sleep
import sys
from d2_transition_scan import (TRIAL, SHELF, FOLDER, source, locked, protocol, fetch, valid,
                                key, guarded, safe, sha, shelf, volume, desk, freeze)


def build(check,store,seal):
    from catalog.services.retrieval import transition_locations as nav
    desk.verify_directory(TRIAL)
    spec = locked(TRIAL/"plan.json",seal)
    valid(spec["protocol"]==protocol(), "protocol")
    manifest = locked(FOLDER/"shelf.json",SHELF)
    items,access,current = shelf(check)
    tables, audit, counts, covered = {}, {}, Counter(), set()
    sampled = {ed:choice["id"] for ed,choice in spec["selection"]}
    version = sha(Path(nav.__file__))
    for n, item in enumerate(items,1):
        book,plan = volume(item,access,store,check,current)
        ed = item["edition"]
        atlas, q = source(book,store,manifest)
        name = key([SHELF,sha(Path(nav.at.__file__)),book.snapshot])
        old = fetch(store,store.get(name))
        audit[ed] = old
        cache = key([version,seal,book.snapshot])
        stamp = store.get(cache)
        if stamp is None:
            table = nav.build(book,plan,atlas,q,check)
            stamp = key(table)
            current()
            store.put(stamp,table)
            store.put(cache,stamp)
        else:
            table = fetch(store,stamp)
        seen = Counter()
        for record,left,right in nav.matches(book,atlas,table,"","all",check):
            seen.update([record[3]])
            if record[0] == sampled.get(ed):
                covered.add(ed)
            counts.update(leads=1,crossed=int(any(len(ref["segments"])>1 for ref in (left,right))))
        valid(all(seen[t]==old["counts"].get(t,0) for t in nav.at.MARK),"missing")
        counts.update(seen)
        tables[ed] = dict(digest=stamp, count=len(table["records"]), grouped=dict(seen))
        current()
        if not n%4:
            print("through",n,counts["leads"],flush=True)
            sleep(.2)
    valid(covered==sampled.keys() and key(audit)==spec["roster"] and
          all(spec["counts"][k]==v for k,v in counts.items()),"different_shelf")
    current()
    receipt = dict(plan=seal,version=version,books=tables,counts=dict(counts))
    print("index",freeze(TRIAL/"locations.json",receipt),dict(counts),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("transition-locations",lambda check,store:build(check,store,sys.argv[1])))

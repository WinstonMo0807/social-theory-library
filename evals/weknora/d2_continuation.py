"""One-revision-at-a-time quote map, restricted to the existing reading shelf."""
from collections import Counter
from pathlib import Path
from time import sleep, monotonic
from d2_voice_scope import (BASE,SHELF,FOLDER,guarded,safe,sha,desk,key,locked,valid,shelf,
                            volume,freeze,source,lexicon,protocol)
from d2_voice_scope_audit import stored

ROOT = BASE/"continuation-1"


def files(q):
    return [sha(Path(q.__file__)),sha(Path(q.reports.cues.__file__)),*protocol(q.speech)]


def run(check,store):
    from catalog.services.retrieval import quote_continuation as q
    ROOT.mkdir(exist_ok=True,mode=0o700)
    desk.verify_directory(ROOT)
    desk.verify_directory(FOLDER)
    manifest=locked(FOLDER/"shelf.json",SHELF)
    entries,counts,present={},Counter(),Counter()
    items,access,current=shelf(check)
    valid({v["edition"] for v in items}==manifest["index"].keys(),"shelf")
    forms=q.speech.Forms(lexicon(store))
    codes=files(q)
    start=monotonic()
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,current)
        atlas,queue=source(book,store,manifest)
        handle=key([q.VERSION,codes,forms.lexicon,book.snapshot,key(atlas),manifest["index"][ed]["queue"]])
        data=store.step("continued-quotes",handle,lambda:q.build(book,plan,atlas,queue,forms,check),current)
        total=data["counts"]
        valid(total["sentences"]==queue["counts"]["lines"] and total.get("saved",0)==len(data["rows"]),"short")
        entry=dict(snapshot=book.snapshot,counts=total,table=[handle,key(data)])
        valid(stored(store,entry)==data,"wrong_copy")
        entries[ed]=entry
        counts.update(total)
        present.update(k for k,v in total.items() if v)
        current()
        if not i%4:
            print("through",i,counts["sentences"],counts["saved"],round(monotonic()-start,1),flush=True)
            sleep(.2)
    current()
    valid(len(entries)==58 and counts["sentences"]==351208 and files(q)==codes and
          lexicon(store).fingerprint==forms.lexicon,"inconsistent")
    report=dict(shelf=SHELF,books=entries,code=codes,lexicon=forms.lexicon,counts=dict(counts),
                editions=dict(present),state="private_locations")
    print("shelf",freeze(ROOT/"shelf.json",report),dict(counts),dict(present),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("continuation",run))

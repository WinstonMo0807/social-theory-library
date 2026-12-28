"""Record signed positions only. No publication or change to search scores."""
from collections import Counter
from pathlib import Path
from time import sleep,monotonic

from d2_voice_scope import (BASE,SHELF,FOLDER,guarded,safe,sha,desk,key,locked,valid,shelf,
                            volume,source,lexicon,protocol,fetch)
from d2_voice_scope_audit import stored

VOICE="a14efb3d5f334a56d084943f92e9236c9cdd844a901d3c9ca9a24f8c6be88c35"
LOG="argument-ranges.status.jsonl"


def files(ar):
    return [sha(Path(ar.__file__)),*protocol(ar.speech)]


def inputs(store,ar):
    desk.verify_directory(FOLDER)
    manifest=locked(FOLDER/"shelf.json",SHELF)
    folder=BASE/"voice-scope-1"
    desk.verify_directory(folder)
    voices=locked(folder/"shelf.json",VOICE)
    forms=ar.speech.Forms(lexicon(store))
    valid(voices["code"]==protocol(ar.speech) and voices["lexicon"]==forms.lexicon and
          voices["shelf"]==SHELF and voices["books"].keys()==manifest["index"].keys(),"voices")
    return manifest,voices,forms


def run(check,store):
    from catalog.services.retrieval import argument_ranges as ar
    manifest,voices,forms=inputs(store,ar)
    entries,counts,present={},Counter(),Counter()
    items,access,current=shelf(check)
    valid({v["edition"] for v in items}==manifest["index"].keys(),"shelf")
    codes=files(ar)
    start=monotonic()
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,current)
        atlas,queue=source(book,store,manifest)
        prior=stored(store,voices["books"][ed])
        handle=key([ar.VERSION,codes,VOICE,voices["books"][ed]["table"],book.snapshot,
                    manifest["index"][ed]["queue"]])
        data=store.step("argument-ranges",handle,lambda:ar.build(book,plan,atlas,queue,prior,forms,check),current)
        ar.verify(book,atlas,prior,forms,data)
        total=data["counts"]
        valid(total["sentences"]==queue["counts"]["lines"] and total.get("voice",0)==len(prior["rows"]),"short")
        entry=dict(snapshot=book.snapshot,counts=total,table=[handle,key(data)])
        valid(stored(store,entry)==data,"wrong_copy")
        entries[ed]=entry
        counts.update(total)
        present.update(k for k,v in total.items() if v)
        current()
        if not i%4:
            print("through",i,counts["sentences"],counts["frames"],round(monotonic()-start,1),flush=True)
            sleep(.2)
    current()
    valid(len(entries)==58 and counts["sentences"]==351208 and files(ar)==codes and
          lexicon(store).fingerprint==forms.lexicon,"inconsistent")
    report=dict(shelf=SHELF,voice=VOICE,books=entries,code=codes,lexicon=forms.lexicon,counts=dict(counts),
                editions=dict(present),state="private_locations")
    stamp=key(report)
    store.put(stamp,report)
    current()
    valid(fetch(store,stamp)==report,"lost_receipt")
    if desk.last(BASE/LOG).get("checkpoint")!=stamp:
        desk.append(BASE,LOG,dict(state="private_locations",checkpoint=stamp,counts=dict(counts)))
    print("shelf",stamp,dict(counts),dict(present),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("argument-ranges",run))

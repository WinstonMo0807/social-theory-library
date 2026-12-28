"""Build private speech locations over the complete ready shelf, with no new model calls."""
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from d2_ordered_read import (BASE,SHELF,FOLDER,guarded,safe,sha,desk,key,fetch,locked,valid,shelf,volume)
from d2_ordered_shelf import freeze
from d2_transition_scan import source
from d2_voice_scope_trial import ROOT


def protocol(s):
    return [sha(Path(m.__file__)) for m in (s,s.intro,s.reports,s.reports.marks,s.transitions,s.notes)]


def lexicon(store):
    from catalog.services.academic_links import vocabulary,MentionIndex
    from context_desk import MANIFEST
    guide=fetch(store,MANIFEST)
    index=MentionIndex(vocabulary({r["work"] for r in guide["books"].values()}))
    valid(index.fingerprint==guide["lexicon"],"lexicon_changed")
    return index


def compile_shelf(check,store):
    from catalog.services.retrieval import attribution_scope as s
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    desk.verify_directory(FOLDER)
    manifest=locked(FOLDER/"shelf.json",SHELF)
    forms=s.Forms(lexicon(store))
    inputs=protocol(s)
    entries={}
    counts=Counter()
    present=Counter()
    items,access,current=shelf(check)
    valid({v["edition"] for v in items}==manifest["index"].keys(),"changed_shelf")
    started=monotonic()
    for i,item in enumerate(items,1):
        current()
        book,plan=volume(item,access,store,check,current)
        ed=item["edition"]
        atlas,queue=source(book,store,manifest)
        handle=key(["speech-scope",inputs,s.protocol(),forms.lexicon,book.snapshot,key(atlas),
                    manifest["index"][ed]["queue"]])
        data=store.step("source-voices",handle,lambda:s.build(book,plan,atlas,queue,forms,check),current)
        s.check_table(book,atlas,data,forms)
        total=data["counts"]
        valid(total["sentences"]==queue["counts"]["lines"] and
              total.get("all",0)==sum(len(v[-1]) for v in data["rows"]) and
              total["sentences"]>=len(data["rows"]),"partial")
        address=[handle,key(data)]
        entries[ed]=dict(counts=total,table=address,snapshot=book.snapshot)
        counts.update(total)
        present.update(k for k,v in total.items() if v)
        current()
        if not i%4:
            print("indexed",i,counts["sentences"],counts["all"],round(monotonic()-started,1),flush=True)
            sleep(.2)
    current()
    valid(len(entries)==58 and counts["sentences"]==351208 and inputs==protocol(s) and
          forms.lexicon==lexicon(store).fingerprint,"inconsistent_manifest")
    report=dict(shelf=SHELF,books=entries,code=inputs,lexicon=forms.lexicon,counts=dict(counts),
                editions=dict(present),state="private_locations")
    print("shelf",freeze(ROOT/"shelf.json",report),dict(counts),dict(present),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("voice-scope",compile_shelf))

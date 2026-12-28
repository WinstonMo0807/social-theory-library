"""Independent first readings spanning strong, weak and undetected source positions.

No grades are created. Randomized order is stable across restarts and for each reviewer's subset.
"""
from collections import Counter
from pathlib import Path
from time import sleep

from d2_voice_scope import (ROOT, SHELF, lexicon, protocol, guarded, safe, sha, locked, freeze, valid,
                            key, shelf, volume, desk, fetch, FOLDER, source)
from d2_voice_scope_audit import stored

LOCATIONS="a14efb3d5f334a56d084943f92e9236c9cdd844a901d3c9ca9a24f8c6be88c35"
AUDIT="7e7d51ecce67592e67b7f2add7334fe181c47b0dbff160ca1d0bcc5688f0507f"
VERSION="voice-scope-readings-1"


def sample(check,store):
    from catalog.services.retrieval import attribution_scope as s, source_reading as sr
    import voice_review
    desk.verify_directory(ROOT)
    record=locked(ROOT/"shelf.json",LOCATIONS)
    audit=locked(ROOT/"audit.json",AUDIT)
    valid(audit["source"]==LOCATIONS and record["shelf"]==SHELF and record["code"]==protocol(s),"stale")
    forms=s.Forms(lexicon(store))
    valid(forms.lexicon==record["lexicon"],"lexicon")
    manifest=locked(FOLDER/"shelf.json",SHELF)
    excluded=set()
    for pointer in [voice_review.PLAN,voice_review.PAIRED,voice_review.NAMED[0]]:
        for item in fetch(store,pointer)["samples"]:
            excluded.add((item["edition"],item["page"]))
    items,access,current=shelf(check)
    samples=[]
    total=Counter()
    for i,item in enumerate(items,1):
        current()
        ed=item["edition"]
        book,plan=volume(item,access,store,check,current)
        atlas,queue=source(book,store,manifest)
        table=stored(store,record["books"][ed])
        s.check_table(book,atlas,table,forms)
        indexed={r[3]:r for r in table["rows"]}
        # Give priority to direct statements. Avoid forcing a choice in a multiple-voice sentence.
        pool=[]
        for run,lines in s.transitions.locate(book,plan,atlas,queue,check):
            for pos,line in enumerate(lines):
                ref=line.proof
                segments=ref["segments"]
                if len(segments)!=1:
                    continue
                seg=segments[0]
                page=seg["page_number"]
                if (ed,page) in excluded or not 6<=page<=len(book.pages)*.93:
                    continue
                if not 26<=seg["end"]-seg["start"]<=245:
                    continue
                entry=indexed.get(ref["id"])
                if entry is not None:
                    parent,frames=s.materialize(book,atlas,entry,forms)
                    valid(parent==ref and entry[:2]==[run,pos],"sentence")
                    if len(frames)!=1:
                        continue
                    frame=frames[0]
                    cls=set(s.categories(frame))
                    group="explicit" if cls & {"name","role"} else "uncertain"
                    preference=0 if "name" in cls else 1
                else:
                    if not set(line.signals)&{"condition","negation","reported","definition","objection","speaker"}:
                        continue
                    group="unmarked"
                    preference=0
                rank=key([VERSION,ref["id"]])
                candidate=dict(edition=ed,page=page,spans=[[page,seg["start"],seg["end"]]],proof=ref["id"],
                               snapshot=book.snapshot,group=group)
                pool.append((preference,rank,candidate))
        seen,used=set(),set()
        for _,_,entry in sorted(pool,key=lambda t:t[:2]):
            group=entry["group"]
            if entry["page"] in used or group in seen:
                continue
            seen.add(group)
            used.add(entry["page"])
            samples.append(entry)
            total[group]+=1
        current()
        if not i%4:
            print("through",i,len(samples),flush=True)
            sleep(.12)
    current()
    valid(forms.lexicon==lexicon(store).fingerprint and len(items)==58 and
          len(samples)==len({v["proof"] for v in samples}),"shelf")
    samples.sort(key=lambda v:key([VERSION,"review",v["proof"]]))
    editions=len({v["edition"] for v in samples})
    report=dict(source=LOCATIONS,audit=AUDIT,method=sha(Path(__file__)),labels=sha(Path(sr.__file__)),
                version=VERSION,counts=dict(total),samples=samples,editions=editions,state="individual_only")
    print("readings",freeze(ROOT/"readings.json",report),editions,dict(total),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("scope-sample",sample))

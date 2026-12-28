"""Separate changed sentence boundaries from different selections, by source page interval."""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path
from time import time_ns

from d2_chapter_lookup_compare import (BASE,SHELF,LOG,STAGING,STATUS,desk,fetch,guarded,key,
                                       safe,sha,valid,freeze,before)
from d2_ordered_units import volume


def overlaps(ref,candidates):
    for a in ref["segments"]:
        for row in candidates:
            for b in row["segments"]:
                if a["page_id"]==b["page_id"] and max(a["start"],b["start"])<min(a["end"],b["end"]):
                    return True
    return False


def compare(check,store,stamp):
    from catalog.services.retrieval import chapter_lookups as look
    from catalog.services.academic_links import MentionIndex,vocabulary
    from route_desk import CATALOGUE
    from django.db import connection
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","database")
    latest=desk.last(BASE/LOG)
    prior=desk.last(BASE/STATUS)["checkpoint"]
    initial=desk.last(BASE/STAGING)
    current=fetch(store,stamp)
    spec=current["inputs"]
    valid(latest["checkpoint"]==stamp and spec["candidate"]==initial["checkpoint"] and
          initial["parent"]==prior and spec["shelf"]==SHELF and spec["protocol"]==look.VERSION and
          spec["code"][0]==sha(Path(look.__file__)) and
          spec["lexicon"]==MentionIndex(vocabulary(set())).fingerprint,"expired")
    records,linked,items,access,vocab,identity,stable=before.authority(check,store,prior)
    source,_,_=linked
    guide=fetch(store,CATALOGUE)
    valid(guide["identity"]==identity and guide["entries"].keys()==current["books"].keys(),"scope")
    _,paths=before.origins(check,store,records,linked,items,access,vocab,stable)
    old={uid for uid,ref in paths}
    totals=Counter()
    width=Counter()
    per_cue=defaultdict(Counter)
    forms=defaultdict(set)
    occurrences=Counter()
    for number,item in enumerate(items,1):
        ed=item["edition"]
        stable()
        book,plan=volume(item,access,store,check,stable)
        queue=fetch(store,source["index"][ed]["queue"])
        atlas=fetch(store,queue["atlas"])
        def load(entry):
            v=store.get(entry[0])
            valid(key(v)==entry[1],"altered")
            return v
        baseline=load(guide["entries"][ed])
        revised=load(current["books"][ed]["table"])["table"]
        valid(baseline["snapshot"]==book.snapshot==revised["snapshot"] and
              revised["atlas"]==queue["atlas"] and baseline["revision"]==item["revision"],"changed_source")
        grouped=defaultdict(list)
        for rows in revised["by_origin"].values():
            for h in rows:
                grouped[h["run"]].append(h)
        after=defaultdict(dict)
        any_cue=defaultdict(dict)
        for r,hits in grouped.items():
            rows=look.rq.reopen(book,plan,atlas,queue,r,queue["model"],check)
            for h in hits:
                n=h["n"]
                ref=rows[n].proof
                valid(ref["id"]==dict(h["context"])[n],"different_position")
                _,b,length=h["span"]
                text="".join(book.verify(ref))
                term=text[b:b+length]
                start=look.body_start(book,ref,atlas["runs"][r]["title"])
                valid(b>=start and len(term)==length and [look.cues.ROLES.index(h["kind"]),*h["cue"]]
                      in look.cues.signals(text[start:],start),"rebound_cue")
                forms[term].add(item["work"])
                occurrences[term]+=1
                width[length]+=1
                uid=h["unit"]
                if uid in old:
                    after[uid,h["kind"]][ref["id"]]=ref
                    any_cue[uid][ref["id"]]=ref
        seen=set()
        for row in baseline["paths"]:
            if not row["edge"]:
                continue
            uid,kind,rid=row["unit"],row["cue"],row["end"]
            triplet=(uid,kind,rid)
            if triplet in seen:
                continue
            seen.add(triplet)
            proof=baseline["positions"][rid]["proof"]
            valid(uid in old and proof["id"]==rid and kind in look.literal.links.CUES,"different_prior")
            book.verify(proof)
            same=after[uid,kind]
            if rid in same:
                label="identical"
            elif overlaps(proof,same.values()):
                label="overlap"
            elif overlaps(proof,any_cue[uid].values()):
                label="overlap_other_cue"
            elif same:
                label="another_selection"
            elif any_cue[uid]:
                label="other_cue_only"
            else:
                label="no_lead"
            totals[label]+=1
            per_cue[kind][label]+=1
        if not number%8:
            print("through",number,sum(totals.values()),flush=True)
    stable()
    valid(desk.last(BASE/STAGING)==initial and desk.last(BASE/LOG)==latest and
          sum(occurrences.values())==current["counts"]["paths"],"changed_material")
    spread={n:dict(forms=sum(len(v)>=n for v in forms.values()),
                   leads=sum(occurrences[k] for k,v in forms.items() if len(v)>=n)) for n in (1,5,10,20,30,50)}
    report=dict(before=CATALOGUE,after=stamp,code=sha(Path(__file__)),state="diagnostic_only",
                results=totals,per_cue=per_cue,length=width,works=spread,meaning_verified=False)
    path=BASE/f"chapter-lookup-positions-{time_ns()}.json"
    print(path.name,freeze(path,report),dict(totals),spread,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("stamp")
    args=parser.parse_args()
    safe(lambda:guarded("chapter-lookup-positions",lambda check,store:compare(check,store,args.stamp)))

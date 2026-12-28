"""Coverage control with the same old drafts, target editions and six original cue classes.
An intersection of candidate identities is not a semantic judgment.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import time_ns

import d2_reading_routes as before
from d2_chapter_lookups import BASE,SHELF,LOG,STAGING,STATUS,desk,fetch,guarded,key,safe,sha,valid
from d2_exam import freeze


def describe(left,right):
    return dict(prior=len(left),now=len(right),both=len(left & right),only_prior=len(left-right),
                only_now=len(right-left))


def run(check,store,stamp):
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.retrieval import chapter_lookups as look
    from route_desk import CATALOGUE
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","database")
    head=desk.last(BASE/LOG)
    report=fetch(store,stamp)
    spec=report["inputs"]
    valid(spec["shelf"]==SHELF and head["checkpoint"]==stamp and
          head["state"]==report["state"]=="private_locations" and
          spec["protocol"]==look.VERSION and spec["code"][0]==sha(Path(look.__file__)) and
          spec["lexicon"]==MentionIndex(vocabulary(set())).fingerprint,"scope")
    prior=desk.last(BASE/STATUS)["checkpoint"]
    changed=desk.last(BASE/STAGING)
    valid(changed["checkpoint"]==spec["candidate"] and changed["parent"]==prior,"wrong_parent")
    receipt,linked,items,access,words,identity,stable=before.authority(check,store,prior)
    old=fetch(store,CATALOGUE)
    valid(old["state"]=="private_diagnostic" and old["identity"]==identity and
          old["entries"].keys()==report["books"].keys()==identity["scope"].keys(),"different_corpus")
    _,paths=before.origins(check,store,receipt,linked,items,access,words,stable)
    units={k[0] for k in paths}
    cues=look.literal.links.CUES
    stable()
    earlier=set()
    later=set()
    all_new=set()
    categories=Counter()
    totals=Counter()
    for ed,entry in report["books"].items():
        check()
        def read(pair):
            data=store.get(pair[0])
            valid(key(data)==pair[1],"stale")
            return data
        baseline=read(old["entries"][ed])
        newer=read(entry["table"])
        valid(baseline["snapshot"]==newer["table"]["snapshot"]==entry["snapshot"] and
              baseline["edition"]==ed and baseline["revision"]==identity["scope"][ed],"different_source")
        for row in baseline["paths"]:
            if not row["edge"]:
                continue
            uid=row["unit"]
            valid(uid in units and row["cue"] in cues and row["end"] in baseline["positions"],"wrong_seed")
            earlier.add((uid,ed,row["cue"],row["end"]))
            totals.update(prior_records=1)
        for src,rows in newer["table"]["by_origin"].items():
            for row in rows:
                uid=row["unit"]
                end,=[ref for n,ref in row["context"] if n==row["n"]]
                all_new.add((uid,ed,row["kind"],end))
                if uid not in units:
                    continue
                valid(any(p["unit"]==uid and p["source"]["edition"]==src for p in paths.values()),"wrong_unit")
                if row["kind"] not in cues:
                    continue
                categories.update([row["location"]])
                later.add((uid,ed,row["kind"],end))
                totals.update(now_records=1,listed=int(row["listed"]))
    stable()
    valid(desk.last(BASE/STATUS)["checkpoint"]==prior and desk.last(BASE/LOG)==head and
          desk.last(BASE/STAGING)==changed and len(units)==receipt["counts"]["proposals"]
          and len(all_new)==report["counts"]["paths"],"drift")
    results={tag:describe({x[:n] for x in earlier},{x[:n] for x in later})
             for n,tag in enumerate(("drafts","editions_by_draft","cues_by_edition","identical_location"),1)}
    breakdown={cue:describe({x[:2] for x in earlier if x[2]==cue},{x[:2] for x in later if x[2]==cue})
               for cue in sorted(cues)}
    content=dict(old=CATALOGUE,now=stamp,source=prior,units=len(units),editions=len(items),
                 protocol=sha(Path(__file__)),state="diagnostic_only",relevance=None,counts=dict(totals),
                 places=dict(categories),by_cue=breakdown,comparison=results)
    path=BASE/f"chapter-lookup-compare-{time_ns()}.json"
    print(path.name,freeze(path,content),results,dict(totals),dict(categories),breakdown,flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("stamp")
    args=parser.parse_args()
    safe(lambda:guarded("chapter-lookup-compare",lambda check,store:run(check,store,args.stamp)))

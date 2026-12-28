"""Build an independent, blinded check of original text outside every recorded candidate.

Reads the frozen primary comparison, including proposals that did not survive
admission. Each edition has its own immutable, restartable scan. No online model,
user judgments, title assumptions or relevance scores are opened.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import sleep
from unittest.mock import patch

from scholar import edition_grade as panel, edition_trial as trial
from scholar.edition_trial import ROOT, desk, session, key, valid, locked, sha, freeze


def ranges(books,records):
    """Record source identity as well as the union of all proposed document ranges."""
    index = {item["edition"]:item for item in books}
    masks = {ed:defaultdict(list) for ed in index}
    for qid,r in records.items():
        for ref in r["refs"].values():
            ed = ref["edition"]
            valid(ed in index and (index[ed]["rev"],index[ed]["asset"])==(ref["revision"],ref["asset"])
                  and ref["segments"],"outside_revision")
            for s in ref["segments"]:
                masks[ed][qid].append([s["page_number"],s["start"],s["end"],s["content_hash"]])
    return masks


def checked(book,raw):
    from catalog.services.knowledge_sources import digest
    out = defaultdict(list)
    for q,intervals in raw.items():
        for n,a,b,signature in intervals:
            valid(all(type(i) is int for i in (n,a,b)) and 1<=n<=len(book.pages)
                  and 0<=a<b<=len(book.pages[n-1].text)
                  and digest(book.pages[n-1].text[a:b])==signature,"bad_original")
            out[q].append([n,a,b])
    return out


def confirm(book,record,masks,queries,engine):
    valid(record["edition"]==book.source["edition"] and record["snapshot"]==book.snapshot
          and record["best"].keys()==queries.keys()==record["counts"].keys(),"wrong_scan")
    blocked = engine.excludes(book,masks,set(queries))
    for q,options in record["best"].items():
        for kind,c in options.items():
            valid(kind in ("control","wording","boundary") and
                  book.evidence(c["spans"])==c["source"],"wrong_candidate")
            text = book.verify(c["source"])
            valid(not any(a<right and b>left for n,a,b in c["spans"]
                          for left,right in blocked.get(q,{}).get(n,())),"overlaps_previous")
            if kind!="control":
                score = len(engine.terms(queries[q]) & engine.terms("".join(text)))
                valid(score>0 and score==c["score"],"bad_match")
            if kind=="boundary":
                valid(len({n for (n,_,_),s in zip(c["spans"],text,strict=True) if s.strip()})>1,
                      "no_boundary")


def prepare(queries,scope,books,engine,seal):
    items,draw = [],{}
    for q in sorted(queries):
        assessment = key([seal,q])
        choices = engine.choose(q,books)
        valid(choices and choices[0][0]=="control","no_controls")
        rows = []
        for kind,candidate in choices:
            ref=candidate["source"]
            uid = key([assessment,ref["id"]])
            valid(uid not in draw and scope.get(ref["edition"])==ref["revision"],"different_source")
            draw[uid] = dict(question=q,kind=kind,source=ref["id"],score=candidate["score"],
                             tie=candidate["tie"])
            rows.append(dict(id=uid,edition=ref["edition"],revision=ref["rev"],asset=ref["asset"],
                             segments=candidate["spans"],page_source=ref,source_revision=ref["revision"],
                             role=None,source=None,adjudicated=False))
        items.append(dict(question=q,assessment=assessment,candidates=sorted(rows,key=lambda c:c["id"])))
    return dict(scope=scope,prompts=queries,items=sorted(items,key=lambda i:i["assessment"])),draw


def run(check,store):
    from catalog.services import academic_reading as source
    from catalog.services.research import unseen_sources as engine
    from catalog.services.retrieval import locators
    from catalog.services.discovery_projection import verify_generation_index
    from readonly import g

    def code():
        return [sha(Path(p)) for p in (__file__,panel.__file__,engine.__file__,source.__file__,
                                      trial.__file__,locators.__file__)]
    before = code()
    (summary,plan,pool,records,_,baseline,extra,items,access,current,watch,budget) = panel.reopen(
        check,store,include_leads=True)
    masks = ranges(items,records)
    scope = {i["edition"]:i["revision"] for i in items}
    queries = pool["questions"]
    valid(len(items)==58 and len(queries)==48 and set(queries)==records.keys(),"bad_scope")
    task = dict(policy=engine.VERSION,width=engine.WIDTH,exposure=panel.EXPOSURE,
                code=before,baseline=baseline,extra=extra,scope=scope,questions=key(queries),
                masks={ed:key(rows) for ed,rows in masks.items()},index=key(verify_generation_index(g)),
                groups=["control","wording","wording","boundary"],publication=False)
    seal = key(task)
    current()
    store.put(seal,task)
    valid(store.get(seal)==task,"not_stored")
    print("plan",seal,extra,flush=True)
    sequence,handles = [],{}
    counts = Counter()
    per_query = {q:Counter() for q in queries}
    for n,item in enumerate(items,1):
        current()
        ed = item["edition"]
        book = source.authorized_volume(item,access,watch)
        cut = checked(book,masks[ed])
        handle = key([seal,ed,book.snapshot])
        def scan():
            return engine.coverage(seal,book,queries,cut,watch)
        record = store.step("source-complement",handle,scan,current)
        confirm(book,record,cut,queries,engine)
        counts.update(record["lengths"])
        for q,c in record["counts"].items():
            per_query[q].update(c)
        handles[ed] = [handle,key(record)]
        sequence.append(record)
        del book
        if n%4==0 or n==len(items):
            current()
            valid(before==code(),"changed_program")
            budget.measure(n,"complement")
            print("checked",n,flush=True)
            sleep(.5)
    valid(scope.keys()==handles.keys() and all(c["excluded"]+c["remaining"]==counts["characters"]
          for c in per_query.values()),"not_exhaustive")
    packet,draw = prepare(queries,scope,sequence,engine,seal)
    current()
    path = ROOT/("complement-"+seal+".json")
    digest = freeze(path,packet)
    valid(locked(path,digest)==packet and path.stat().st_size<=6_000_000,"bad_packet")
    totals = Counter(v["kind"] for v in draw.values())
    counts.update(candidates=len(draw),editions=len(items),questions=len(queries),
                  cross_page=sum(len({s[0] for s in c["segments"]})>1 for p in packet["items"]
                                 for c in p["candidates"]))
    report = dict(plan=seal,desk=digest,scans=handles,counts=dict(counts),draw=draw,
                  coverage={q:dict(c) for q,c in per_query.items()},totals=dict(totals),
                  academic_acceptance=None,model_calls=0,publication=False)
    current()
    stamp = key(report)
    store.put(stamp,report)
    valid(store.get(stamp)==report,"receipt")
    print("complement",stamp,"desk",digest,dict(counts),dict(totals),flush=True)


if __name__=="__main__":
    ArgumentParser().parse_args()
    with patch.object(session,"Probe",trial.StrictProbe):
        session.safe(lambda:session.protected("source-complement",False,run))

"""Prespecified audit sample of passages omitted from all five top-20 lists.

No new retrieval, question generation, ranking feedback or inferred relevance.
One sampling unit is a physical source interval for a question, not a hit count.
"""
from collections import Counter,defaultdict
from pathlib import Path

from contexts.session import protected
from scholar.desk_packet import ROOT,attach,cli,freeze,key,limited,load,locked,safe,sha,study,valid

VERSION = "scholar-outside-1"
PER_STRATUM = 2


def position(loc):
    spans = tuple((s["page_number"],s["start"],s["end"]) for s in loc["segments"])
    valid(spans and all(type(a) is type(b) is type(c) is int and a>0 and 0<=b<c
                        for a,b,c in spans),"invalid_intervals")
    valid(all(a[0]<b[0] or (a[0]==b[0] and a[2]<=b[1]) for a,b in zip(spans,spans[1:])),
          "unordered_intervals")
    return loc["edition"],loc["revision"],loc["asset"],spans


def draw(seal,qid,refs,arms,traces):
    valid(set(arms)==set(traces)==set(study.ARMS),"partial_paths")
    index,identities,hashes = {},{},{}
    members = defaultdict(set)
    by_stage = {tag:{} for tag in ("raw","short","top")}
    for arm in study.ARMS:
        raw,short = traces[arm]
        for tag,branch in zip(("raw","short","top"),(raw,short,arms[arm]),strict=True):
            pool = by_stage[tag][arm] = set()
            for doc in branch:
                if doc not in index:
                    loc = refs[doc]
                    pos = index[doc] = position(loc)
                    fingerprint = (loc["checksum"],tuple(s["content_hash"] for s in loc["segments"]))
                    valid(loc["anchor"] and identities.setdefault(loc["anchor"],pos)==pos and
                          hashes.setdefault(pos,fingerprint)==fingerprint,"ambiguous_location")
                    members[pos].add(doc)
                pool.add(index[doc])
        valid(by_stage["top"][arm]<=by_stage["short"][arm]<=by_stage["raw"][arm],"broken_trace")
    raw,short,top = (set.union(*by_stage[tag].values()) for tag in ("raw","short","top"))
    stages = {"before_shortlist":raw-short,"after_shortlist":short-top}
    valid(raw==top|set.union(*stages.values()) and len(raw)==len(top)+sum(map(len,stages.values())),
          "lost_position")
    counts = dict(considered=len(raw),in_original=len(top))
    picked,details = [],[]
    for tag,available in stages.items():
        counts[tag] = len(available)
        ordered = sorted(available,key=lambda p:(key([VERSION,seal,qid,tag,p]),p))
        for pos in ordered[:PER_STRATUM]:
            doc = min(members[pos],key=lambda d:(refs[d]["anchor"],d))
            picked.append(doc)
            # The separate receipt, never the reviewer view, contains the sampling stratum.
            details.append(dict(position=key(pos),anchor=refs[doc]["anchor"],stratum=tag,
                                size=len(available),sample=min(PER_STRATUM,len(available)),
                                paths={a:("short" if pos in by_stage["short"][a] else "raw"
                                          if pos in by_stage["raw"][a] else "absent") for a in study.ARMS}))
    valid(len(set(picked))==len(picked) and all(index[d] not in top for d in picked),"repeated_item")
    return picked,details,counts


def ticket(stamp,qid,refs,picked,scope):
    # Grouping is question-local. No arm name, original rank, sample tag, hypothesis or score.
    valid(len(picked)==len(set(picked))<=2*PER_STRATUM,"invalid_draw")
    rows = []
    for doc in picked:
        loc = refs[doc]
        edition,revision,asset,spans = position(loc)
        hashes = [s["content_hash"] for s in loc["segments"]]
        valid(scope.get(edition) and loc["anchor"] and revision and asset and loc["checksum"] and
              all(hashes),"incomplete_reference")
        rows.append(dict(id=key([stamp,qid,loc["anchor"]]),anchor=loc["anchor"],edition=edition,
                         revision=revision,segments=[list(p) for p in spans],asset=asset,
                         checksum=loc["checksum"],segment_hashes=hashes,source_revision=scope[edition],
                         relevance_grade=None,page_checked=None,quote_checked=None,attribution_checked=None,
                         conditions_checked=None,review_seconds=None,role=None,source=None,adjudicated=False))
    valid(len({r["id"] for r in rows})==len(rows),"duplicate_anchor")
    return dict(question=qid,assessment=key([stamp,qid]),answerable=None,
                candidates=sorted(rows,key=lambda r:r["id"]))


def sample(check,store,args):
    from matched_shelf import verified
    watch,budget = limited(store,check)
    _,review,g,editions,access,scope,records,current = load(watch,store,args)
    original = locked(ROOT/"desk.json",args.desk)
    valid(original["prompts"]==review["questions"] and original["scope"]==scope,"different_desk")
    cards = {row["question"]:row for row in original["items"]}
    stamp = key([VERSION,PER_STRATUM,args.review,args.desk])
    counts,output,manifest = Counter(),[],{}
    for i,(qid,row,arms,traces) in enumerate(records(),1):
        watch()
        top = {k:row["refs"][k] for branch in arms.values() for k in branch}
        record = dict(key=qid,seal=review["stamp"],arms=arms,refs=top)
        valid(attach(record,review["cards"][qid],review["stamp"],scope)==cards[qid],"changed_pool")
        docs,strata,tally = draw(review["stamp"],qid,row["refs"],arms,traces)
        bound = verified(g,docs,access,editions,watch) if docs else {}
        valid(bound.keys()==set(docs) and all(loc==row["refs"][doc] for doc,loc in bound.items()),
              "changed_reference")
        block = ticket(stamp,qid,bound,docs,scope)
        valid(not {c["anchor"] for c in block["candidates"]}&{c["anchor"] for c in cards[qid]["candidates"]},
              "overlap")
        output.append(block)
        manifest[qid] = dict(draw=strata,counts=tally)
        counts.update(tally)
        counts.update(questions=1,items=len(docs),empty=int(not docs))
        if i%4==0:
            current()
            budget.measure(i,"outside")
    current()
    valid(len(cards)==len(output)==48 and cards.keys()==manifest.keys() and counts["items"]>0,
          "partial_audit")
    packet = dict(scope=scope,prompts=review["questions"],items=sorted(output,key=lambda c:c["assessment"]))
    path = ROOT/(VERSION+".json")
    digest = freeze(path,packet)
    valid(locked(path,digest)==packet,"lost_packet")
    current()
    receipt = dict(code=sha(Path(__file__)),version=VERSION,sample_limit=PER_STRATUM,
                   original=args.desk,desk=digest,draws=manifest,counts=dict(counts),relevance=None)
    rid = freeze(ROOT/(VERSION+"-draw.json"),receipt)
    print("sample",digest,"receipt",rid,dict(counts),flush=True)


if __name__=="__main__":
    args = cli(desk=True)
    safe(lambda:protected("scholar-outside",False,lambda check,store:sample(check,store,args)))

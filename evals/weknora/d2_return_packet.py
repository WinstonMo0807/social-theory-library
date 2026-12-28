"""Prepare a mixed, reviewer-only queue. Does not load answers, scores or system identities."""
import sys

from d2_return_sample import guarded, safe, shelf, FOLDER, locked, BASE, key, valid, freeze
from d2_return_matrix import LOCK


def location(entry):
    return key([entry["edition"],entry["revision"],entry["segments"]])


def mix(question, assessment, anchors, contexts):
    """Keep distinct source intervals, collapse identical ones. No ranking, direction or role."""
    entries = {}
    for c in anchors:
        valid(not c["adjudicated"] and c["relevance_grade"] is None, "unmasked")
        entries.setdefault(location(c),c)
    for r in contexts:
        line = r["line"]
        valid(r["role"] is None and r["speaker"] is None and r["related"] is None and r["qualified"] is None,
              "prelabel")
        c = dict(edition=line["edition"],revision=line["rev"],asset=line["asset"],
                 source_revision=line["revision"],page_source=line,
                 segments=[[s["page_number"],s["start"],s["end"]] for s in line["segments"]])
        entries.setdefault(location(c),c)
    items = [dict(c,id=key(["return-review-1",assessment,k])) for k,c in entries.items()]
    return dict(question=question,assessment=assessment,candidates=sorted(items,key=lambda r:r["id"]))


def run(check,store):
    from catalog.services.academic_reading import authorized_volume
    from blind_review import rebound
    stamp, = sys.argv[1:]
    report = locked(FOLDER/"supplement.json",stamp)
    prompts = locked(FOLDER/"queries.json",locked(FOLDER/"questions.lock.json",LOCK)["questions"])
    sealed = locked(FOLDER/"review.json",report["queue"])
    valid({q["question"] for q in sealed}==prompts.keys() and len(prompts)==24,"queries")
    items,statuses,current = shelf(check)
    allowed = {b["edition"]:b for b in items}
    scope = {k:v["revision"] for k,v in allowed.items()}
    packets, sources = [], {}
    for q in sealed:
        current()
        entry = mix(q["question"],q["assessment"],q["candidates"],q["contexts"])
        for c in entry["candidates"]:
            valid(scope[c["edition"]]==c["source_revision"],"version")
            if "page_source" in c:
                sources.setdefault(c["edition"],[]).append(c["page_source"])
        packets.append(entry)
    for ed, refs in sources.items():
        current()
        book = authorized_volume(allowed[ed],statuses,check,raw_only=True)
        for ref in refs:
            book.verify(ref)
    ids = [c["id"] for q in packets for c in q["candidates"]]
    valid(len(set(ids))==len(ids) and all(q["candidates"] for q in packets),"duplicate")
    current()
    payload = dict(seal=stamp,scope=scope,prompts=prompts,items=sorted(packets,key=lambda q:q["assessment"]))
    print("packet",len(prompts),len(ids),sum(map(len,sources.values())),
          freeze(BASE/"paired-review-return-1.json",payload))


if __name__=="__main__":
    safe(lambda:guarded("return-review",run))

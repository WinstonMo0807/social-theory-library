"""Read-only trace of notebook routes under real active scopes, without using held-out questions."""
from argparse import ArgumentParser
from pathlib import Path
from collections import Counter
from time import monotonic, time_ns
from d2_reading_routes import (load_routes, BASE, key, sha, safe, valid, guarded)
from d2_outline_questions import freeze


def audit(check, store, stamp):
    from readonly import g
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import route_documents as doc, route_search as search
    from d2_four import summary
    people = get_user_model().objects.filter(is_active=True)
    admin, reader = (people.get(username="stl-test-"+k) for k in ("admin","reader"))
    volumes, identity, items, access, stable = load_routes(check,store,stamp)
    scope,gen = identity["scope"], identity["generation"]
    t = monotonic()
    parts = list(volumes(scope))
    def subset(allowed):
        return (p for p in parts if p["edition"] in allowed)
    guide = search.ReadingGuide(subset,scope,gen,check)
    ms = round(1000*(monotonic()-t),1)
    counts = Counter(positions=len(guide.positions),terms=len(guide.postings),documents=len(guide.documents))
    def deny(action, kind=ValueError):
        try:
            action()
        except kind:
            counts.update(refused=1)
            return
        raise ValueError("unexpected_access")
    deny(lambda:doc.resolve(reader,guide,g,"",stable),PermissionError)
    deny(lambda:guide.suggest("",{},gen))
    deny(lambda:guide.suggest("",scope,"stale"))
    deny(lambda:guide.suggest("",scope,gen,selected="stale"))
    deny(lambda:search.ReadingGuide(subset,{},gen,check))
    ed = next(iter(scope))
    deny(lambda:search.ReadingGuide(subset,{ed:"changed"},gen,check))
    statuses,scopes = doc.expected_scope(admin, guide, g)
    valid(set(statuses) == set(access), "wrong_access")
    keys = sorted(guide.documents)
    for i in range(0,len(keys),64):
        stable()
        rows = doc.reconstruct(guide,g,statuses,scopes,keys[i:i+64],check)
        counts.update(checked=len(rows))
        if i%512==0:
            print("current",counts["checked"],flush=True)
    latency = []
    examples = {}
    for pid, edges in guide.outgoing.items():
        check()
        src = guide.positions[pid]["proof"]["edition"]
        offered = guide.suggest("",scope,gen,selected=pid,limit=20)
        valid(offered and all(x.via==pid and x.link and x.document in guide.documents for x in offered),
              "missing_link")
        counts.update(seeds=1,hits=len(offered))
        for target, path in edges:
            dst = guide.positions[target]["proof"]["edition"]
            if dst != src:
                examples.setdefault((src,dst), (pid,target,path))
    counts.update(two_books=len(examples))
    touched = set()
    for (src,dst),(pid,target,path) in examples.items():
        check()
        selected = {ed:scope[ed] for ed in (src,dst)}
        pair = search.ReadingGuide(subset,selected,gen,check)
        options = pair.suggest("",selected,gen,selected=pid,limit=20)
        valid(all(pair.documents[s.document]["edition"] in selected for s in options)
              and any(v["edge"]==path["edge"] for v in pair.paths[target]), "escaped_pair")
        if src in touched:
            continue
        touched.add(src)
        t = monotonic()
        related, rows = doc.resolve(admin,pair,g,"",stable,selected=pid)
        latency.append(round(1000*(monotonic()-t),1))
        valid(rows and [r["id"] for r in rows] == [s.document for s in related], "wrong_documents")
        counts.update(live=len(rows))
        for hidden in (path["unit"], path["edge"], pid, target, scope[dst],
                       guide.positions[target]["proof"]["segments"][0]["page_id"]):
            surviving = search.ReadingGuide(subset,selected,gen,check,withdrawn=[hidden])
            valid(all(r["edge"]!=path["edge"] for routes in surviving.paths.values()
                      for r in routes), "withdrawal")
            counts.update(withdrawn=1)
        restored = search.ReadingGuide(subset,selected,gen,check)
        valid(restored.suggest("",selected,gen,selected=pid,limit=20)==options, "changed_restore")
    for ed in scope:
        check()
        only = search.ReadingGuide(subset,{ed:scope[ed]},gen,check)
        valid(all(r["origin_edition"]==ed for routes in only.paths.values() for r in routes) and
              all(r["edition"]==ed for r in only.documents.values()), "foreign_origin")
        counts.update(singles=1)
    stable()
    valid(doc.expected_scope(admin,guide,g)==(statuses,scopes) and counts["checked"]==counts["documents"]
          and len(touched)>0 and counts["hits"]>0,"not_exercised")
    summary_data = dict(map=stamp, code=[sha(Path(m.__file__)) for m in (doc,search)]+[sha(Path(__file__))],
                        build_ms=ms, calls=summary(latency),counts=dict(counts), scorable=False)
    name = BASE/("reading-routes-"+str(time_ns())+".json")
    print(name.name,freeze(name,summary_data),summary_data,flush=True)


if __name__ == "__main__":
    cli=ArgumentParser()
    cli.add_argument("stamp")
    args=cli.parse_args()
    safe(lambda:guarded("route-check",lambda check,store:audit(check,store,args.stamp)))

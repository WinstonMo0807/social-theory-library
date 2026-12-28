"""Probe private backlinks on a frozen five-arm panel. Never score relevance from membership."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from d2_four import summary
from scholar import current_routes, edition_grade as panel, edition_trial as trial
from scholar.edition_trial import session, key, sha, valid


def inspect(view, graph, hits, response, complete):
    """Check both directions independently against physical spans, not just document membership."""
    from catalog.services.retrieval.parallel_reading import included
    docs = defaultdict(list)
    for doc,loc in hits.items():
        for s in loc["segments"]:
            docs[loc["edition"],s["page_number"]].append(doc)
    seen = {}
    for pid,position in view.positions.items():
        proof = position["proof"]
        first = proof["segments"][0]
        candidates = docs.get((proof["edition"],first["page_number"]),())
        whole = {d for d in candidates if included(proof,hits[d])}
        if whole:
            seen[pid] = whole
    expected = {uid for pid in seen for uid,_ in graph.backlinks.get(pid,()) if uid in complete}
    result = response["units"]
    valid(not response["publication"] and response["academic_acceptance"] is None and
          len(result)==len(expected) and {r["unit"] for r in result}==expected,"missing_interpretation")
    counts = Counter(reads=1,windows=len(hits),attached=int(bool(result)),units=len(result))
    sources,origins,extras,roles = set(),set(),set(),set()
    for row in result:
        uid = row["unit"]
        link = graph.links[uid]
        valid(row["state"]=="machine_draft" and row["version"]==view.readings.pages[uid].version and
              tuple((p["excerpt"],p["role"]) for p in row["evidence"])==link.evidence,"different_roles")
        for p in row["evidence"]:
            pid = p["excerpt"]
            ref = response["originals"][pid]
            valid(ref==view.positions[pid]["proof"] and set(p["hits"])==seen.get(pid,set()),"wrong_hit")
            sources.add(pid)
            if p["hits"]:
                origins.add(pid)
                valid(p["coverage"]=="whole","not_whole")
            else:
                overlap = any(a["page_number"]==b["page_number"] and
                              a["start"]<b["end"] and b["start"]<a["end"]
                              for loc in hits.values() if loc["edition"]==ref["edition"]
                              for a in ref["segments"] for b in loc["segments"])
                valid(p["coverage"]==("overlap" if overlap else "outside"),"wrong_extent")
                extras.add(pid)
                roles.add((pid,p["role"]))
    valid(sources==response["originals"].keys() and not origins & extras, "duplicated_source")
    counts.update(origins=len(origins),additional=len(extras),extended=int(bool(extras)))
    counts.update(role for _,role in roles)
    return counts,origins,extras


def run(check,store,after):
    from catalog.services.research import result_readings as api, unseen_sources
    from scholar import exit_coverage
    from catalog.services.retrieval import route_documents, parallel_reading
    def code():
        return [sha(Path(m.__file__)) for m in (panel,trial,api,current_routes,
                                                route_documents,parallel_reading,exit_coverage,unseen_sources)]+[sha(Path(__file__))]
    before = code()
    _,_,_,records,traces,base,_,items,access,live,watch,budget = panel.reopen(check,store)
    print("rebound",base,flush=True)
    g,admin,books,permissions,view,current,identity,_,_,graph = current_routes.prepare(
        check,store,after,with_graph=True)
    valid(books==items and access==permissions and len(books)==len(view.scope)==58,
          "different_scope")
    from django.contrib.auth import get_user_model
    reader = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    try:
        api.ResultReadings(reader,g,view,graph,watch)
    except PermissionError:
        pass
    else:
        raise ValueError("reader_accepted")
    engine = api.ResultReadings(admin,g,view,graph,watch)
    paths = {(path["unit"],pid) for pid,branches in view.paths.items()
             for path in branches if not path["edge"]}
    complete = {uid for uid,link in graph.links.items()
                if all((uid,pid) in paths for pid,_ in link.evidence)}
    valid(complete==engine.groups.keys(),"incomplete_links")
    print("usable",len(complete),identity["counts"],flush=True)
    total,elapsed = defaultdict(Counter),defaultdict(list)
    comparison,details = Counter(),{}
    coverage = defaultdict(Counter)
    pairs = (("A","C"),("B","C"),("C","A"),("C","B"),("C","D"),("C","D2"),("D","C"),("D2","C"))
    for i,(qid,r) in enumerate(records.items(),1):
        signatures = {}
        origins,extras = {},{}
        start = key(r["arms"])
        valid(set(r["arms"])=={"A","B","C","D","D2"},"different_arms")
        for arm,rank in r["arms"].items():
            watch()
            hits = {doc:r["refs"][doc] for doc in rank}
            valid(len(rank)==len(hits)<=20,"duplicate_window")
            t = monotonic()
            response = engine.resolve(hits)
            elapsed[arm].append(round(1000*(monotonic()-t),2))
            stats,origins[arm],extras[arm] = inspect(view,graph,hits,response,complete)
            total[arm].update(stats)
            signatures[arm] = key(response)
        valid(key(r["arms"])==start,"reranked")
        lost = set(r["arms"]["C"])-set(traces[qid]["D2"][1])
        lost_sources = {pid for pid in origins["C"] if set(view.positions[pid]["whole"]) & lost}
        comparison.update(early_exits=len(lost),with_originals=len(lost & engine.by_window.keys()),
                          no_longer_whole=len(lost_sources-origins["D2"]),
                          absent_from_both=len(lost_sources-origins["D2"]-extras["D2"]),
                          C_extra_not_whole_D2=len(extras["C"]-origins["D2"]))
        ranges = {}
        for src,dst in pairs:
            name = src+"_to_"+dst
            measured = exit_coverage.compare(r["refs"], r["arms"][src], traces[qid][dst][1], r["arms"][dst],
                                             (view.positions[p]["proof"] for p in extras[dst]))
            coverage[name].update(measured)
            ranges[name] = dict(measured)
        details[qid] = dict(ranks=start,responses=signatures,source_coverage=ranges)
        if i%4==0:
            live()
            current()
            budget.measure(i,"backlinks")
            print("confirmed",i,flush=True)
    live()
    current()
    valid(len(details)==48 and before==code() and current_routes.fingerprint(view)==identity["routes"],
          "changed_probe")
    valid(coverage["C_to_D2"]["skipped"]==comparison["early_exits"] and
          all(c["queries"]==len(details) for c in coverage.values()),"inconsistent_coverage")
    receipt = dict(code=before,exposure=panel.EXPOSURE,base=base,source=identity,
                   source_coverage={k:dict(v) for k,v in coverage.items()},
                   complete=len(complete),details=details,counts={k:dict(x) for k,x in total.items()},
                   comparison=dict(comparison),reader_denied=True,models=0,publication=False,
                   academic_acceptance=None)
    stamp = key(receipt)
    store.put(stamp,receipt)
    valid(store.get(stamp)==receipt,"lost_report")
    print("backlinks",stamp,receipt["counts"],dict(comparison))
    print("elapsed_ms",{k:summary(v) for k,v in elapsed.items()})
    for name,counts in coverage.items():
        print("coverage",name,dict(counts))


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    args = cli.parse_args()
    with patch.object(session,"Probe",trial.StrictProbe):
        session.safe(lambda:session.protected("result-readings",False,
                     lambda check,store:run(check,store,args.after)))

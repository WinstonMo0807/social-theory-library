"""Repair private draft dependencies and add new primary excerpts without rescanning the shelf."""
from collections import Counter, defaultdict
from pathlib import Path

from d2_companion import CATALOGUE, load_routes
from d2_ordered_wiki import sources, guarded, safe, key, sha, valid
from d2_excerpt_windows import current_windows


def build(check,store):
    import chapter_thread_desk as ui
    from catalog.services.retrieval import ordered_routes as ext, ordered_wiki, reading_dependencies as rd
    from catalog.services.retrieval.route_search import ReadingGuide
    items,access,docs,stages,preview,_,_,fresh=sources(check)
    volumes,identity,_,_,stable=load_routes(check,store,CATALOGUE)
    baseline=store.get(CATALOGUE)
    valid(key(baseline)==CATALOGUE and identity["units"]==stages[0][0]["checkpoint"],"wrong_baseline")
    scope=identity["scope"]
    generation=identity["generation"]
    entries=dict(baseline["entries"])
    metrics=Counter()
    expected=defaultdict(set)
    selected={}
    roles=defaultdict(set)

    for n,item in enumerate(items,1):
        check()
        ed=item["edition"]
        if ed not in stages[-1][2]["books"]:
            continue
        fresh()
        stable()
        prior,=volumes({ed:scope[ed]})
        book=ui.authorized_volume(item,access,check)
        records,view=ui.ui.rebuild(book,docs[ed],stages[-1],check)
        for entry in (e for r in records for e in r["entries"]):
            uid=entry["unit"]["id"]
            valid(uid not in selected,"duplicate")
            selected[uid]={p["ref"]["id"] for p in entry["selected"]}
        for node in view.graph.nodes.values():
            if node["kind"]=="引据":
                pid,=node["refs"]
                expected[node["id"]].update(uid for uid,refs in selected.items() if pid in refs)
            if node["kind"]=="relation":
                roles[node["id"]].add(node["target"])

        def windows(proofs):
            metrics["new_positions"]+=len(proofs)
            return current_windows(book,item,proofs,access,check)
        candidate=ext.extend(book,records,view,prior,generation,windows,check)
        valid(prior["positions"].items()<=candidate["positions"].items()
              and prior["documents"].items()<=candidate["documents"].items()
              and [p for p in prior["paths"] if p["edge"]]==[p for p in candidate["paths"] if p["edge"]],
              "lost_existing")
        valid(ext.extend(book,records,view,candidate,generation,None,check)==candidate,"not_repeatable")
        metrics["updated_editions"]+=1
        stamp=key(candidate)
        stable()
        if store.get(stamp) is None:
            store.put(stamp,candidate)
        valid(ui.artifact(stamp)==candidate,"write_failed")
        entries[ed]=[stamp,stamp]
        print("edition",n,"direct",sum(not p["edge"] for p in candidate["paths"]),flush=True)
    fresh()
    stable()

    def read(wanted):
        valid(wanted.items()<=scope.items(),"foreign_scope")
        for ed in sorted(wanted):
            check()
            yield ui.artifact(*entries[ed])

    guide=ReadingGuide(read,scope,generation,check)
    index=rd.ReadingDependencies(guide,check)
    valid(dict(index.originals)==selected and len(selected)==stages[-1][2]["counts"]["proposals"],"not_all")
    for kind,changes in (("excerpt",expected),("relation",roles)):
        for i,(dep,targets) in enumerate(changes.items()):
            if i%32==0:
                check()
            change=index.impact([dep])
            valid(targets and change.pages==targets and change.routes==set().union(
                *(index.by_unit[u] for u in targets)),"incomplete_hold")
            metrics[kind+"_withdrawals"]+=1
            metrics[kind+"_uses"]+=len(targets)
    # Exercise the actual query view with a shared source. A comparison is not
    # permission to re-introduce a suppressed judgment through the second book.
    dep=max(expected,key=lambda d:len(expected[d]))
    held=ReadingGuide(read,scope,generation,check,withdrawn=[dep])
    active={p["unit"] for paths in held.paths.values() for p in paths}
    valid(active==selected.keys()-expected[dep],"retained_stale_path")
    metrics.update(editions=len(entries),positions=len(guide.positions),drafts=len(selected),
                   direct=sum(map(len,selected.values())),retained=len(active),documents=len(guide.documents),
                   comparisons=sum(map(len,index.edges.values())),shared=len(expected[dep]))
    stable()
    fresh()
    report=dict(protocol=ext.VERSION,state="private_diagnostic",baseline=CATALOGUE,
                identity=identity,preview=preview,entries=entries,counts=dict(metrics),
                code={p.name:sha(p) for p in [Path(__file__),Path(ext.__file__),
                      Path(ordered_wiki.__file__),Path(rd.__file__)]},expert_judgment=None)
    stamp=key(report)
    if store.get(stamp) is None:
        store.put(stamp,report)
    valid(ui.artifact(stamp)==report,"changed_result")
    store.event(ext.VERSION,stamp,"readonly",counts=dict(metrics))
    print(stamp,dict(metrics),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("ordered-routes",build))

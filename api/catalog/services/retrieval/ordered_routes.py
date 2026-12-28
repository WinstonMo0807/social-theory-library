"""Extend an authorized reading map without indexing generated text or re-running old searches."""
from ..academic_reading import ensure
from . import reading_routes as routes
from .ordered_wiki import selected_dependencies

VERSION = "ordered-reading-1"


def extend(book, records, view, previous, generation, windows, check):
    """Require an append-only replay of these units and their evidence on this edition."""
    check()
    ensure(previous["snapshot"]==book.snapshot and previous["edition"]==book.source["edition"]
           and previous["generation"]==generation and previous["version"]==routes.VERSION
           and previous["revision"]==book.source["revision"], "changed_volume")
    paths=routes.source_paths(book,records,view)
    dependencies={}
    for record in records:
        check()
        for entry in record["entries"]:
            uid=entry["unit"]["id"]
            ensure(uid not in dependencies, "duplicate_unit")
            dependencies[uid]=selected_dependencies(view,entry) | {record["source"]["model"]}
    extended={k:sorted(set(p["deps"])|dependencies[k[0]]) for k,p in paths.items()}
    positions=dict(previous["positions"])
    documents=dict(previous["documents"])
    prior=set()
    result=[]
    for path in previous["paths"]:
        if path["edge"]:
            result.append(path)
            continue
        key=path["unit"],path["origin"]
        ensure(key not in prior and key in paths and path["end"]==key[1] and
               path["origin_edition"]==book.source["edition"] and path["deps"] in
               (paths[key]["deps"],extended[key]),
               "changed_direct_path")
        prior.add(key)

    missing={}
    for (_,pid),row in paths.items():
        if pid in positions:
            ensure(positions[pid]["proof"]==row["source"],"changed_location")
        else:
            missing[pid]=row
    if missing:
        check()
        refs=windows([row["source"] for row in missing.values()])
        added=routes.compile_volume(book,list(missing.values()),refs,generation,check)
        ensure(not added["unavailable"] and added["positions"].keys()==missing.keys(),"incomplete_coverage")
        positions.update(added["positions"])
        for doc,addr in added["documents"].items():
            ensure(documents.setdefault(doc,addr)==addr,"changed_anchor")

    direct=[]
    for (uid,pid),deps in extended.items():
        direct.append(dict(unit=uid,origin=pid,end=pid,origin_edition=book.source["edition"],
                           deps=deps,edge=None,cue=None))
    check()
    return dict(previous,positions=positions,documents=documents,paths=direct+result,
                unavailable=sorted(set(previous["unavailable"])-positions.keys()))

"""Refresh Mac lookup after a complete reading round. Only private source keys and ranges."""
from argparse import ArgumentParser
from pathlib import Path

from books import reading_loop
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from scholar import current_routes


def partition(view, groups, check):
    """One immutable partition per edition. Omit comparisons and incomplete groups."""
    parts = {ed:dict(edition=ed,revision=rev,generation=view.generation,positions={},documents={},
                     paths=[],groups={}) for ed,rev in view.scope.items()}
    for uid,(version,link) in sorted(groups.items()):
        check()
        part = parts[link.edition]
        part["groups"][uid] = dict(edition=link.edition,version=version,needs_scope=link.needs_scope,
                                   revisit=link.needs_context,evidence=[list(e) for e in link.evidence])
        for pid,_ in link.evidence:
            row = view.positions[pid]
            valid(row["proof"]["edition"]==link.edition,"different_book")
            direct = [p for p in view.paths[pid] if p["unit"]==uid and p["edge"] is None]
            valid(len(direct)==1 and direct[0]["origin"]==direct[0]["end"]==pid,"missing_direct_path")
            part["paths"].extend(direct)
            part["positions"][pid] = row
            for doc in row["windows"]:
                part["documents"][doc] = view.documents[doc]
    return parts


def synchronize(check, store, source):
    import compiled_sources_desk as ui
    from catalog.services.research.result_readings import ResultReadings
    from catalog.services.retrieval import route_documents, route_search

    state = ui.heads()
    heads = [h["checkpoint"] for h in state]
    valid(heads[0]==source,"old_reading")
    before = desk.last(BASE/ui.STATUS)
    program = ui.signature()
    visible = ui.eligible(state)
    g,user,items,_,view,current,identity,_,_,graph = current_routes.prepare(
        check,store,source,with_graph=True)
    valid(len(items)==len(view.scope)==58 and heads==list(reading_loop.heads(identity)),
          "different_compilation")
    engine = ResultReadings(user,g,view,graph,check)
    parts = partition(view,engine.groups,check)
    slots = {}
    for ed,part in parts.items():
        check()
        part["version"] = route_search.VERSION
        handle = key(part)
        store.put(handle,part)
        slots[ed] = dict(revision=part["revision"],handle=handle,count=len(part["groups"]))
    index = dict(version=ui.VERSION,code=program,writer=sha(Path(__file__)),heads=heads,
                 generation=str(g.pk),inputs=key(identity),volumes=slots,publication=False,
                 academic_acceptance=None)
    ui.validate(index,state,g,program)
    # Use the same reader as the Mac handler. Check every reverse edge before moving the pointer.
    restored,units = ui.scoped(index,view.scope,visible,check)
    valid(units.keys()==engine.groups.keys() and restored.positions.keys()==engine.by_excerpt.keys()
          and all(units[uid]["version"]==version and units[uid]["evidence"]==[list(p) for p in link.evidence]
                  for uid,(version,link) in engine.groups.items())
          and restored.positions.items()<=view.positions.items() and restored.documents.items()<=view.documents.items(),
          "different_materialization")
    stamp = key(index)
    store.put(stamp,index)
    current()
    valid(ui.artifact(stamp)==index and ui.heads()==state and program==ui.signature()
          and desk.last(BASE/ui.STATUS)==before and
          route_documents.expected_scope(user,restored,g)==engine.authority,"changed_before_link")
    check()
    changed = before.get("checkpoint")!=stamp
    if changed:
        desk.append(BASE,ui.STATUS,dict(checkpoint=stamp,heads=heads))
    valid(desk.last(BASE/ui.STATUS)["checkpoint"]==stamp,"lost_pointer")
    print("compiled-sources",stamp,"updated",changed,"editions",len(parts),
          "with_drafts",sum(bool(p["groups"]) for p in parts.values()),"complete_groups",len(units),
          "positions",len(restored.positions),"windows",len(restored.documents),
          "uses",sum(len(p["paths"]) for p in parts.values()),flush=True)
    return stamp


def run(check,store,args):
    source = args.source
    if args.plan:
        report = reading_loop.drive(check,store,reading_loop.Journal(store,args.plan),args.sessions,
                                    first_limit=args.first_limit,second_limit=args.second_limit)
        source = report["source"]
    synchronize(check,store,source)


if __name__=="__main__":
    cli = ArgumentParser()
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source",help="Current source, refresh only, no inference.")
    mode.add_argument("--plan",help="Resume the guarded reading loop and refresh after its final control.")
    cli.add_argument("--sessions",type=int,choices=range(9),default=0)
    cli.add_argument("--first-limit",type=int,choices=(1,2,3),default=1)
    cli.add_argument("--second-limit",type=int,choices=(1,2,3),default=1,
                     help="At most this many serial second-reading batches in the same numbered group.")
    args = cli.parse_args()
    if args.source and (args.sessions or args.first_limit!=1 or args.second_limit!=1):
        cli.error("reading options require an existing plan")
    safe(lambda:protected("compiled-sources",bool(args.sessions),lambda check,store:run(check,store,args)))

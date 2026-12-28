"""Check an actual increment under two independent withdrawals in a private in-memory copy."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from books import knowledge
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from scholar import current_routes


def added(before, after, check):
    """Require an additive change in the same generation. Never authorize from an older receipt."""
    valid(before.keys()==after.keys(), "changed_scope")
    old, new = {}, {}
    for edition, left in before.items():
        check()
        right = after[edition]
        valid(left["revision"]==right["revision"] and left["generation"]==right["generation"]
              and edition==left["edition"]==right["edition"], "changed_revision")
        for field in ("groups","positions","documents"):
            valid(left[field].items()<=right[field].items(), "not_additive")
        valid(Counter(map(key,left["paths"]))<=Counter(map(key,right["paths"])), "lost_path")
        for volume, rows in ((left,old),(right,new)):
            valid(not rows.keys() & volume["groups"].keys()
                  and all(r["edition"]==edition for r in volume["groups"].values()), "wrong_draft")
            rows.update(volume["groups"])
    return new.keys()-old.keys(),new


def choose(new, active, links, targets, backlinks):
    """Prefer a new example sharing exact characters and using them in different roles."""
    choices = []
    for uid in sorted(new & active & targets.keys()):
        link = links[uid]
        for pid,role in link.evidence:
            sharing = {(u,r) for u,r in backlinks[pid] if u in active and u!=uid}
            if sharing:
                choices.append((not any(r!=role for _,r in sharing),-len(sharing),uid,pid))
    valid(bool(choices),"need_shared_new_evidence")
    same,_,uid,pid = min(choices)
    return uid,pid,not same


def exercise(graph, items, new, check, current):
    from catalog.services.research import book_knowledge as bk, scan_dependencies
    live = graph.snapshot()
    active = set(live["units"])
    links,task = graph.links,graph.task
    uid,pid,different = choose(new,active,links,task.targets,graph.backlinks)
    ed = links[uid].edition
    source, = [r for r in items if r["edition"]==ed]
    valid(source["access"]=="public","not_a_worksheet_source")
    affected = {u for u in active if links[u].edition==ed}
    peers = {(u,role) for u,role in graph.backlinks[pid] if u in active}
    valid({u for u,_ in peers}<=affected and 1<len(affected)<len(active),"inadequate_control")
    public = {(r["edition"],r["asset"],r["rev"]) for r in items if r["access"]=="public"}
    saved = task.sync()
    state = list(task.readings.state)
    retained = frozenset(state[1])
    valid(not retained & {uid,source["rev"]},"already_withdrawn")
    clone = bk.BookKnowledge(task.readings.index.guide,links,list(task.pages.values()),public,
                             lambda:tuple(state),check)
    reads = clone.task.readings
    verified = set(task.readings.available(check).positions)
    valid(knowledge.check_links(clone,verified,check)==live,"changed_baseline")
    baseline = scan_dependencies.render(clone,active,check)
    prior,first,results = active,None,[]
    for step,(manual,revision) in enumerate(((True,False),(True,True),(True,False),(False,False)),1):
        check()
        current()
        missing = affected if revision else ({uid} if manual else set())
        expected = active-missing
        holds = ({uid} if manual else set()) | ({source["rev"]} if revision else set())
        state[:] = [key([saved[0],step,sorted(holds)]), retained | holds]
        clone.task.sync()
        valid(not reads.pages.keys()-expected and all(reads.get(u) is None for u in missing),
              "visible_before_check")
        valid(all(u in reads.pending and reads.get(u) is None for u in expected-prior),
              "restored_without_check")
        snap = knowledge.check_links(clone,verified,check)
        valid(snap["units"].keys()==expected,"wrong_active_set")
        actual = {(page.unit,role) for role,_,page in clone.lookup(excerpt=pid)}
        valid(actual=={p for p in peers if p[0] in expected},"lost_independent_explanation")
        visible = reads.available(check)
        if revision:
            valid(not any(p["proof"]["edition"]==ed for p in visible.positions.values())
                  and not any(p["edition"]==ed for p in visible.documents.values()), "retired_location")
        view = scan_dependencies.render(clone,expected,check)
        diff = bk.delta(live,snap)
        valid(set(diff["pages"]["changed"])=={clone.task.targets[u] for u in missing
              if u in clone.task.targets}, "missed_working_page")
        if step==1:
            first = (snap,view)
        if step==3:
            valid(first==(snap,view),"reinstated_other_hold")
        if step==4:
            valid(live==snap and baseline==view,"different_restore")
        results.append(dict(draft_held=manual,revision_held=revision,withdrawn=len(missing),
                            reopened=len(expected-prior),uses=len(actual),active=len(expected),
                            sheets=len(diff["pages"]["changed"]),routes=view["routes"],
                            positions=view["positions"]))
        prior=expected
    current()
    valid(task.sync()==saved and graph.snapshot()==live,"authority_changed")
    return dict(choice=key([uid,pid]),multiple_roles=different,steps=results)


def run(check,store,old,new):
    import compiled_sources_desk as app
    from django.db import connection
    from catalog.services.research.result_readings import ResultReadings
    from catalog.services.retrieval import route_documents
    with connection.cursor() as db:
        db.execute("show transaction_read_only")
        valid(db.fetchone()[0]=="on","not_read_only")
    state,program = app.heads(),app.signature()
    last=desk.last(BASE/app.STATUS)
    valid(last["checkpoint"]==new and new!=old, "different_index")
    a,b=map(app.artifact,(old,new))
    valid(a["version"]==b["version"]==app.VERSION and a["code"]==b["code"]==program
          and a["generation"]==b["generation"] and a["heads"][0]!=b["heads"][0]
          and all(r["publication"] is False and r["academic_acceptance"] is None for r in (a,b)),
          "different_generation")
    g,admin,items,_,view,fresh,identity,_,_,graph = current_routes.prepare(
        check,store,b["heads"][0],with_graph=True)
    app.validate(b,state,g,program)
    valid(key(identity)==b["inputs"] and len(items)==58 and
          a["volumes"].keys()==b["volumes"].keys()==view.scope.keys(),"different_inputs")
    engine = ResultReadings(admin,g,view,graph,check)

    def current():
        check()
        fresh()
        valid(app.heads()==state and desk.last(BASE/app.STATUS)==last and program==app.signature()
              and engine.authority==route_documents.expected_scope(admin,view,g), "changed_authority")

    def load(index):
        parts={}
        for ed,meta in index["volumes"].items():
            check()
            part=app.artifact(meta["handle"])
            valid(meta["revision"]==part["revision"]==view.scope[ed] and
                  part["generation"]==str(g.pk) and len(part["groups"])==meta["count"],"wrong_partition")
            parts[ed]=part
        return parts

    current()
    change,units = added(load(a),load(b),check)
    valid(change and units.keys()==engine.groups.keys() and all(
        units[u]["version"]==v and units[u]["evidence"]==[list(p) for p in link.evidence]
        for u,(v,link) in engine.groups.items()),"different_drafts")
    outcome=exercise(graph,items,change,check,current)
    summary=dict(added=len(change),needs_scope=sum(units[u]["needs_scope"] for u in change),
                 revisit=sum(units[u]["revisit"] for u in change),
                 roles=dict(Counter(r for u in change for _,r in units[u]["evidence"])))
    proof=dict(before=old,after=new,code=sha(Path(__file__)),summary=summary,trial=outcome,
               model_calls=0,online=False,authority_writes=0,publication=False,academic_acceptance=None)
    current()
    stamp=key(proof)
    store.put(stamp,proof)
    valid(app.artifact(stamp)==proof,"lost_receipt")
    print("increment",stamp,summary,outcome,flush=True)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("old")
    cli.add_argument("new")
    args=cli.parse_args()
    safe(lambda:protected("verify-reading-increment",False,lambda c,s:run(c,s,args.old,args.new)))

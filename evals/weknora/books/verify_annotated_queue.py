"""Two existing native selections on one current 58-edition reading graph.

No connection to WeKnora. Historical pages are independently checked and rebound before a
separate offline transport starts at local version one. Never write to their real journals.
"""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from copy import copy
from pathlib import Path
import resource
from tempfile import mkdtemp
from time import monotonic
from unittest.mock import patch

from books import knowledge, verify_annotated_holds as audit
from books.shelf_session import scheduled_pause
from contexts import preflight, session
from contexts.batch_guard import BatchGuard
from corrections.restart import Journal
from d2_discourse_plan import BASE, desk, key, sha, valid
from resource_cycle import inactive
from scholar import current_routes
from scholar.edition_trial import StrictProbe


def sheets(admin,items,statuses,receipt,proof,check,current):
    import wiki_review_desk as old, wiki_increment_desk as later, compiled_sources_desk as source
    from catalog.services.research import annotated_holds as ah, worksheet_evidence as ev
    current()
    first=old.inspect(admin,{"op":"wikiHistory"})
    second=later.resolve(admin,{"op":"wikiIncrement"})
    valid(first["matched"] and first["versions"]==11 and first["links"]==153
          and not first["live"] and first["kb"]==second["kb"] and first["slug"]!=second["slug"],
          "different_selection")
    expected=desk.last(BASE/later.STATUS)
    valid(expected["checkpoint"]==proof,"stale_increment")
    plan=source.artifact(source.artifact(proof)["seal"])
    history=source.artifact(old.AUDIT)
    prior,=history["series"]
    prior_data=source.artifact(source.artifact(history["preview"])["inputs"]["preview"])
    prior_seal=source.artifact(source.artifact(old.PROOF)["seal"])["stages"][-1]
    visible=source.eligible(source.heads())
    results=[]
    for n,group,checksum,links in ((prior["index"],prior["projection"],prior_seal,153),
                                  (plan["edition"],plan["selection"],plan["stages"][-1],1119)):
        current()
        item=items[n-1]
        ed=item["edition"]
        valid(item["access"]=="public","unavailable")
        part=source.artifact(receipt["books"][ed])
        earlier=(prior_data["books"][ed] if not results else
                 source.artifact(source.artifact(plan["receipt"])["books"][ed])["entry"])
        book,rows,queue,title=knowledge.reopen(item,statuses,part,check)
        findings=ev.attribution.assess(book,part,rows,source.artifact,check)
        selected,_=knowledge.subset(book,rows,earlier)
        sheet,=(s for s in ev.wiki.pages(book,selected,queue,title,check)
                if s.spec["page_metadata"]["projection"]==group)
        subset=[r for r in selected if any(e["unit"]["id"] in sheet.blocks for e in r["entries"])]
        view=ah.AnnotatedHolds(book,subset,sheet,findings,visible,check,current,expected=checksum)
        valid(audit.positions(view,view.original)==links,"different_links")
        results.append((view,rows))
        print("rebound",n,len(view.original.scope),links,flush=True)
    current()
    return results


def select(view,records,graph,active,check):
    from catalog.services.research import book_review,source_use_impact as impact
    book=view.inputs[0]
    index=graph.task.readings.index
    review=book_review.EditionReview(book,records,graph.links.keys(),check)
    intervals=impact.InputRanges(review,records,check)
    targets=defaultdict(set)
    for origin,links in index.edges.items():
        for edge,(_,pid) in links.items():
            proof=index.guide.positions[pid]["proof"]
            if proof["edition"]==book.source["edition"]:
                targets[pid].add((edge,origin))
    for pid in targets:
        intervals.compare(index.guide.positions[pid]["proof"])
    witnesses={p["id"]:p for r in view.inputs[1] for p in r["context"]}
    choices=[]
    for i,(mid,(direct,other)) in enumerate(view.uses.items()):
        if i%64==0:
            check()
        if not direct:
            continue
        ref=witnesses[mid]
        effect=impact.Exposure.merge(intervals.affected(
            s["page_id"],s["page_number"],s["start"],s["end"]) for s in ref["segments"])
        if mid not in effect.parents or not (direct | other)<=effect.affected:
            continue
        independent={edge for pid in effect.targets for edge,origin in targets[pid]
                     if origin in active-effect.affected}
        across=len(set(s["page_number"] for s in ref["segments"]))>1
        rank=(bool(independent),across,bool(other),len(direct),len(other),len(independent),mid)
        choices.append((rank,effect))
    valid(choices,"missing_control")
    rank,effect=max(choices,key=lambda x:x[0])
    impact.preview(index,effect)
    return effect,dict(across=rank[1],cited=rank[3],context=rank[4],independent_targets=rank[5])


def routes(guide):
    return {(path["unit"],path["origin"],pid,path["edge"])
            for pid,series in guide.paths.items() for path in series}


def exercise(folder,original,bindings,selected,catalogue,g,admin,editions,public,check,current):
    from catalog.services.research import annotated_queue as aq, book_knowledge as bk
    from catalog.services.retrieval.wiki_updates import synchronize
    from tests.test_citation_changes import Native

    task=original.task
    before=task.sync()
    raw=task.readings.index
    eligible=set(task.readings.pages)
    verified=set(task.readings.available(check).positions)
    baseline=original.snapshot()
    state=list(before)
    trial=bk.BookKnowledge(raw.guide,original.links,list(task.pages.values()),public,
                           lambda:tuple(state),check)
    valid(knowledge.check_links(trial,verified,check)==baseline,"different_clone")
    candidate=copy(catalogue)
    candidate.readings=trial.task.readings
    prior=candidate.restrict(admin,g,editions)
    paths=routes(prior)
    homes,transport,pins={},{},[]
    for view,_ in bindings:
        page=view.original.page
        group=page["spec"]["page_metadata"]["projection"]
        home=folder/group
        home.mkdir(mode=0o700)
        journal,native=Journal(home),Native()
        valid(synchronize(page,journal,native,lambda:key([native.kb,page]))=="written","bad_seed")
        pins.append((view,aq.Destination(aq.digest(native.kb),1,key(journal.read(1,"verified")),key(page))))
        homes[group]=home
        transport[group]=native

    def connect(group):
        return Journal(homes[group]),transport[group]

    q=aq.AnnotatedQueue(trial.task,pins,current)
    valid(len(q.deliver(connect,check,limit=2))==2 and not q.pending,"first_check")
    steps=[]
    previous=eligible
    for i,subset in enumerate(((0,1),(1,),()),1):
        current()
        disputed=frozenset(k for j in subset for k in selected[j].dependencies)
        affected={u for j in subset for u in selected[j].affected}
        expected=eligible-affected
        state[:]=[key([before[0],i,sorted(disputed)]),before[1]|disputed]
        q.sync()
        try:
            prior.check_scope(prior.scope,prior.generation)
        except ValueError:
            pass
        else:
            raise AssertionError("old_read_still_available")
        readings=trial.task.readings
        valid(all(readings.get(u) is None for u in (eligible-expected) | (expected-previous))
              and set(readings.pages)<=expected,"exposed_before_validation")
        pending=len(readings.pending)
        valid(pending and len(q.pending)==(2 if i==1 else 1),"wrong_batch")
        valid(not q.deliver(connect,check,limit=2),"early_delivery")
        snapshot=knowledge.check_links(trial,verified,check)
        valid(snapshot["units"].keys()==expected,"retained_interpretation")
        active=candidate.restrict(admin,g,editions)
        wanted={p for p in paths if p[0] in expected and raw.route_keys[p] not in readings.blocked.routes}
        valid(routes(active)==wanted and set(active.positions)=={p[2] for p in wanted}
              and all(set(posts)<=active.positions.keys() for posts in active.postings.values()),
              "divergent_index")
        cross=sum(bool(edge) and uid in expected for uid,src,pid,edge in paths-wanted)
        if i==1:
            first=min(q.pending)
            transport[first].interrupt=True
            try:
                q.deliver(connect,check)
            except TimeoutError:
                pass
            else:
                raise AssertionError("missing_interruption")
            j,n=connect(first)
            valid(len(n.rows)==2 and j.read(2,"intent") and not j.read(2,"verified"),"no_pending_ack")
            n.interrupt=False
            q=aq.AnnotatedQueue(trial.task,pins,current)
        outcomes=[]
        while q.pending:
            result=q.deliver(connect,check)
            valid(len(result)==1,"no_progress")
            outcomes.append(result[0][1])
        valid(not q.deliver(connect,check) and len(outcomes)==(2 if i==1 else 1),"duplicate_write")
        total=Counter()
        for view,_ in pins:
            group=view.original.page["spec"]["page_metadata"]["projection"]
            projection=q.prepared(group)
            live=projection.page
            j,n=connect(group)
            valid(projection.scope.keys()==view.original.scope.keys() & expected
                  and n.read()["content"]==live["draft"]["content"] and
                  j.read(len(n.rows),"verified")["proof"]==key(live["draft"]["dependencies"]),
                  "wrong_worksheet")
            total.update(links=audit.positions(view,projection),visible=len(projection.scope),
                         groups=len(projection.graph.collection(kind="shared_excerpt")))
        steps.append(dict(cases=len(subset),pending=pending,removed=len(previous-expected),
                     restored=len(expected-previous),eligible=len(expected),routes=len(wanted),
                     lost_optional=cross,positions=len(active.positions),status=outcomes,**total))
        print("phase",i,steps[-1],flush=True)
        previous,prior=expected,active
    valid(snapshot==baseline==original.snapshot() and task.sync()==before and
          current_routes.fingerprint(prior)==current_routes.fingerprint(catalogue.restrict(admin,g,editions))
          and all(len(n.rows)==3 and n.rows[0]["content"]==n.rows[-1]["content"] for n in transport.values()),
          "incomplete_restore")
    current()
    return steps


def run(check,store,args):
    from django.db import connection
    import compiled_sources_desk as app, wiki_review_desk, wiki_increment_desk
    from catalog.services.research import annotated_queue as aq, annotated_holds,source_use_impact
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","not_readonly")
    started=monotonic()
    def code():
        return [sha(Path(p)) for p in (__file__,aq.__file__,annotated_holds.__file__,
              source_use_impact.__file__,knowledge.__file__,current_routes.__file__,audit.__file__,
              wiki_review_desk.__file__,wiki_increment_desk.__file__)]
    source=code()
    state=app.heads()
    valid(state[0]["checkpoint"]==args.after and inactive(),"different_edition")
    folder=Path(mkdtemp(prefix="annotated-queue-",dir=BASE))
    print("offline",folder.name,flush=True)
    g,admin,items,access,guide,fresh,identity,catalogue,_,graph=current_routes.prepare(
        check,store,args.after,with_graph=True)
    def current():
        fresh()
        valid(app.heads()==state and desk.last(BASE/wiki_increment_desk.STATUS)["checkpoint"]==args.proof,
              "changed_branch")
    current()
    public={tuple(i[k] for k in ("edition","asset","rev")) for i in items if i["access"]=="public"}
    bindings=sheets(admin,items,access,app.artifact(args.after),args.proof,check,current)
    active=set(graph.task.readings.pages)
    cases=[select(v,rows,graph,active,check) for v,rows in bindings]
    print("cases",[s for _,s in cases],flush=True)
    steps=exercise(folder,graph,bindings,[e for e,_ in cases],catalogue,g,admin,
                   list(guide.scope),public,check,current)
    current()
    valid(len(items)==58 and len(steps)==3 and inactive() and code()==source,"lost_authority")
    report=dict(after=args.after,proof=args.proof,original=wiki_review_desk.PROOF,identity=key(identity),
                code=source,selection=[s for _,s in cases],steps=steps,source_counts=identity["counts"],
                routes=len(routes(guide)),baseline_links=1272,transport="isolated_in_memory",online=False,
                generated=0,published=False,academic_acceptance=None,
                elapsed=round(monotonic()-started,2),
                rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//2**20)
    stamp=key(report)
    store.put(stamp,report)
    valid(store.get(stamp)==report,"lost_receipt")
    print("verified",stamp,report["source_counts"],report["routes"],report["elapsed"],report["rss_mib"])


class Foreground(StrictProbe):
    def __init__(self):
        super().__init__()
        self.due=0

    def read(self):
        status=super().read()
        if status==1 and monotonic()>=self.due:
            if scheduled_pause() or not preflight.continuity():
                self.reason="foreground"
                return "held"
            self.due=monotonic()+1
        return status


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("after")
    cli.add_argument("proof")
    args=cli.parse_args()
    preflight.main(False)
    with patch.object(session,"TrialGuard",BatchGuard),patch.object(session,"Probe",Foreground):
        session.safe(lambda:session.protected("annotated-queue",False,lambda check,store:run(check,store,args)))

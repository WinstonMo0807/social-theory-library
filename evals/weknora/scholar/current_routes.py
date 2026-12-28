"""Build the D2 arm from the current reading, not the first 197 proposals.

No question bank, labels or service writes here. Control strings come from the
current primary sources and are deliberately excluded from relevance evaluation.
"""
from argparse import ArgumentParser, Namespace
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from books import knowledge, shelf_step
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_scholar_trial import limited, ROUTES


def fingerprint(guide):
    return key([guide.generation, guide.scope, guide.positions, guide.documents,
                {pid:sorted(key(p) for p in paths) for pid,paths in guide.paths.items() if paths}])


def prepare(check, store, after, *, sample=False, with_graph=False):
    """Reopen the current chapter, access and correction authorities. No saved grant."""
    import book_review_desk as ui
    from django.contrib.auth import get_user_model
    from readonly import g
    from catalog.services.research import (book_review, reading_attribution as ra, reading_candidates as rc,
        reading_terms, scan_queue, scan_dependencies as sd, reading_alternatives as alt)
    from catalog.services.retrieval import route_documents, reading_dependencies, route_search
    watch, _ = limited(store, check)
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,Namespace(after=after,resume=None))
    admin = get_user_model().objects.get(username="stl-test-admin",is_active=True)
    valid(set(route_documents.available(admin))==set(access), "denied")
    layout = ui.artifact(plan["layout"])
    report = ui.artifact(plan["knowledge"])
    visible = set(alt.usable(report,desk.last(BASE/sd.STATUS),layout,sd.VERSION,scan_queue.INDEX))
    heads = (desk.last(BASE/ui.bc.STATUS),desk.last(BASE/book_review.STATUS))
    old = ui.artifact(ROUTES)
    hidden, inspected, excluded, controls = set(), set(), {}, {}
    def code():
        return [sha(Path(m)) for m in (__file__,knowledge.__file__,shelf_step.__file__,ui.__file__,
                rc.__file__,reading_terms.__file__,ra.__file__,sd.__file__,alt.__file__,
                route_documents.__file__,reading_dependencies.__file__,route_search.__file__)]
    start = code()

    def inspect(n,book,records,units):
        ed = items[n-1]["edition"]
        part = ui.artifact(receipt["books"][ed])
        eligible = set(units)
        valid(ed == part["edition"] and not inspected.intersection(eligible), "different_book")
        inspected.update(eligible)
        findings = ra.assess(book,part,records,ui.artifact,watch)
        valid(eligible == findings.keys(),"lost_voice")
        allowed = ra.eligible(visible,findings)
        hidden.update((eligible & visible)-allowed)
        disputed = reading_terms.disputed_for(layout,ed,records)
        spans = reading_terms.Intervals(book,records,disputed,watch)
        excluded[ed] = dict(spans.excluded)
        if not sample or not allowed:
            return
        # Deterministically sample one actual quotation per book. Prefer a new
        # passage absent from the old route map. Never retain the literal in a report.
        prior = ui.artifact(*old["entries"][ed])["positions"]
        probes = []
        for row in records:
            watch()
            for entry in row["entries"]:
                uid = entry["unit"]["id"]
                if uid not in allowed:
                    continue
                for p in entry["selected"]:
                    ref = p["ref"]
                    if p["role"] != "supports" or not spans.allows(ref):
                        continue
                    literal = "".join(book.verify(ref))
                    if not 4 <= len(literal) <= 160 or literal.lstrip().startswith(('"','“')):
                        continue
                    if len(route_search.tokens(literal)) < 2:
                        continue
                    probes.append((ref["id"] in prior, ref["id"], uid, literal))
        if probes:
            controls[ed] = min(probes)

    stamp,live,graph,raw,verified,state,_,links,_,_ = knowledge.run(
        check,store,False,inspect_book=inspect,expected=heads)
    current()
    valid(stamp==plan["knowledge"] and live==report["result"] and inspected==links.keys()
          and raw.generation==str(g.pk) and raw.scope==old["identity"]["scope"]
          and set(raw.scope)=={i["edition"] for i in items}, "different_receipt")
    allowed = visible-hidden
    retired = set(state[1])
    blocked = retired | set(layout["contexts"]) | hidden
    state[:] = [key([after,stamp,plan["layout"],sorted(blocked)]), blocked]
    graph.task.sync()
    snapshot = knowledge.check_links(graph,verified,watch)
    valid(snapshot["units"].keys()==allowed and snapshot["units"].items()<=live["units"].items(),
          "unverified_reading")
    catalogue = rc.BookCandidates(graph.task.readings,excluded,current,watch)
    inventory = [i["edition"] for i in items]
    guide = catalogue.restrict(admin,g,inventory)
    direct = {p["unit"] for paths in guide.paths.values() for p in paths if not p["edge"]}
    valid(direct <= allowed and all(pid in verified for pid in guide.positions), "unbound_location")
    stats = dict(editions=len(items),drafts=len(inspected),layout=len(inspected-visible),title=len(hidden),
                 eligible=len(allowed),with_direct=len(direct),omitted_positions=len(catalogue.omitted),
                 positions=len(guide.positions),documents=len(guide.documents),
                 comparisons=sum(bool(p["edge"]) for ps in guide.paths.values() for p in ps))
    current()
    valid(start==code(),"program_changed")
    identity = dict(source=after, knowledge=stamp, layout=plan["layout"], generation=str(g.pk),
                    code=start, scope=key(guide.scope), routes=fingerprint(guide),
                    held=key(sorted(blocked)), counts=stats, publication=False, academic_acceptance=None)
    result = g,admin,items,access,guide,current,identity,catalogue,controls
    return (*result,graph) if with_graph else result

def audit(check,store,after):
    from django.contrib.auth import get_user_model
    from catalog.services.retrieval import route_documents
    g,admin,items,_,full,current,identity,partition,controls = prepare(check,store,after,sample=True)
    print("ready",key(identity),identity["counts"],flush=True)
    reader = get_user_model().objects.get(username="stl-test-reader",is_active=True)
    editions = [r["edition"] for r in items]
    valid(len(editions)==58 and len(controls)>=2,"no_controls")
    chosen = [ed for ed in editions if ed in controls]
    try:
        partition.restrict(reader,g,chosen[:2])
    except PermissionError:
        pass
    else:
        raise ValueError("reader_accepted")

    stats = Counter()
    trials = []
    for n,ed in enumerate(chosen):
        current()
        known,pid,unit,text = controls[ed]
        valid(pid in full.positions and any(path["unit"]==unit and not path["edge"]
              for path in full.paths[pid]), "lost_sample")
        stats["controls"] += 1
        stats["outside_prior"] += int(not known)
        pair = [ed,chosen[(n+1)%len(chosen)]]
        for name,scope in (("one",[ed]),("pair",pair),("shelf",editions)):
            view = full if name=="shelf" else partition.restrict(admin,g,scope)
            valid(view.scope.keys()==set(scope) and
                  all(p["origin_edition"] in scope for ps in view.paths.values() for p in ps)
                  and all(d["edition"] in scope for d in view.documents.values()), "scope_leak")
            offers,rows = route_documents.resolve(admin,view,g,text,check)
            valid([o.document for o in offers]==[r["id"] for r in rows]
                  and len(offers)<=8 and all(view.documents[o.document]["edition"] in scope
                  and partition.readings.allows(o) for o in offers),"wrong_offer")
            match = [i+1 for i,o in enumerate(offers) if o.document in full.positions[pid]["whole"]]
            stats[name+"_resolved"] += len(rows)
            stats[name+"_whole"] += bool(match)
            stats[name+"_direct"] += any(o.excerpt==pid for o in offers)
            trials.append([name,key(scope),pid,key([asdict(o) for o in offers]),min(match,default=None)])
        if (n+1)%4==0:
            print("checked",n+1,flush=True)
    current()
    valid(fingerprint(full)==identity["routes"],"changed_projection")
    result = dict(identity=identity,kind="quotation_check_only",outcomes=dict(stats),
                  trials=trials,reader_denied=True,models=0,publication=False,academic_acceptance=None)
    stamp = key(result)
    store.put(stamp,result)
    valid(store.get(stamp)==result,"lost_probe")
    current()
    print("locator",stamp,key(identity),dict(stats),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    args = cli.parse_args()
    safe(lambda:protected("current-routes",False,lambda check,store:audit(check,store,args.after)))

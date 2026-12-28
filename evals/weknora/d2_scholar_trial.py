"""Private query-only run. A pass over original-page links reveals no outcomes."""
from argparse import ArgumentParser
from dataclasses import asdict
from functools import partial
import os
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from d2_chapter_budget import ChapterBudget
from d2_companion import CATALOGUE, load_routes
from d2_discourse_plan import guarded, safe
from d2_ordered_wiki import sources
from d2_scholar_plan import (BASE, ROOT, ROUTES, desk, freeze, key, locked, open_plan,
                             pin, sha, valid)
from d2_unseen import TrialGuard, protection
from pressure_guard import mac_level


def guides(check, store, *, both=False):
    from django.contrib.auth import get_user_model
    from readonly import g
    from catalog.services.retrieval import route_documents, ordered_routes, ordered_wiki, reading_dependencies
    from catalog.services.retrieval.route_search import ReadingGuide
    import route_desk as ui
    import d2_ordered_routes
    items, access, _, stages, preview, _, _, fresh = sources(check)
    volumes, identity, old, perms, stable = load_routes(check,store,CATALOGUE)
    data = ui.artifact(ROUTES)
    modules = [d2_ordered_routes, ordered_routes, ordered_wiki, reading_dependencies]
    valid(ROUTES==ui.CATALOGUE and data["preview"]==preview and data["baseline"]==CATALOGUE
          and data["protocol"]==ordered_routes.VERSION and data["state"]=="private_diagnostic"
          and data["code"]=={Path(m.__file__).name:sha(Path(m.__file__)) for m in modules}
          and data["identity"]==identity and identity["units"]==stages[0][0]["checkpoint"]
          and items==old and access==perms and data["entries"].keys()==identity["scope"].keys(),
          "different sources")
    admin = get_user_model().objects.get(username="stl-test-admin",is_active=True)
    def current():
        fresh()
        stable()
        valid(set(route_documents.available(admin))==set(access),"changed access")

    def extended(wanted):
        valid(wanted.items()<=identity["scope"].items(),"wrong scope")
        for ed in sorted(wanted):
            check()
            part = ui.artifact(*data["entries"][ed])
            valid(part["edition"]==ed,"wrong edition")
            yield part

    current()
    active = {"197":ReadingGuide(extended,identity["scope"],identity["generation"],check)}
    if both:
        active["82"] = ReadingGuide(volumes,identity["scope"],identity["generation"],check)
    current()
    return g, admin, identity, items, access, active, current


def limited(store, check):
    from resource_cycle import host
    budget = ChapterBudget(store,host.sample)
    def watch():
        check()
        if monotonic()>=budget.next_sample:
            budget.measure(0,"scholar")
    watch()
    return watch, budget


def replay(check,store,stamp):
    from catalog.services.retrieval import route_documents
    watch,budget = limited(store,check)
    plan,batches = open_plan(watch,stamp)
    g,admin,identity,_,_,active,current = guides(watch,store,both=True)
    bindings = {}
    for i,(qid,q) in enumerate((row for batch in batches for row in batch.items()),1):
        def calculate():
            calls = {}
            for version,guide in active.items():
                watch()
                offers,rows = route_documents.resolve(admin,guide,g,q,watch)
                valid([o.document for o in offers]==[p["id"] for p in rows],"wrong binding")
                calls[version] = key([asdict(o) for o in offers])
            return dict(qid=qid, plan=stamp, calls=calls)
        handle = key(["scholar-bindings",stamp,qid])
        row = store.step("scholar-bindings",handle,calculate,current)
        valid(row["qid"]==qid and row["plan"]==stamp and row["calls"].keys()==active.keys(),"wrong receipt")
        bindings[qid] = row["calls"]
        if i%4==0:
            budget.measure(i,"saved")
            print("queries checked",i,flush=True)
            sleep(.4)
    current()
    valid(len(bindings)==48 and pin(watch)==plan["code"],"drift")
    receipt = dict(plan=stamp, identity=key(identity), bindings=bindings)
    print("bindings",freeze(ROOT/"bindings.json",receipt),flush=True)


def headroom(check,monitor,read=mac_level,wait=sleep):
    samples = []
    for _ in range(5):
        check()
        samples.append(read())
        if samples[-1] not in (1,2):
            break
        wait(1)
    if len(samples)!=5 or samples.count(1)<2 or not set(samples)<={1,2}:
        monitor.log("deferred.tsv",str(samples))
        print("deferred",samples,flush=True)
        raise InterruptedError("headroom")


def attest(stamp, binding, batches, identity):
    receipt = locked(ROOT/"bindings.json",binding)
    valid(receipt["plan"]==stamp and receipt["identity"]==key(identity) and
          receipt["bindings"].keys()==(batches[0].keys()|batches[1].keys()) and
          all(row.keys()=={"82","197"} for row in receipt["bindings"].values()), "incomplete replay")
    return receipt["bindings"]


def run(stamp,binding,number):
    import d2_third as third
    import d2_unseen_matrix as driver
    from d2_route_matrix import supplement
    os.umask(0o077)
    desk.verify_directory(ROOT)
    folder = ROOT/str(number)
    desk.verify_directory(folder)
    with TrialGuard(ROOT,"scholar-online") as monitor:
        def guard():
            protection(monitor.check)
        headroom(guard, monitor)
        from readonly import g
        from theory_jobs import Archive
        from catalog.services.retrieval import route_budget, route_documents
        import theory_matrix
        from matched_shelf import verified
        with Archive(BASE/"artifacts") as store:
            check,budget = limited(store,guard)
            plan,batches = open_plan(check,stamp)
            generation,admin,identity,items,access,active,current = guides(check,store)
            valid(g==generation,"generation")
            expected = attest(stamp,binding,batches,identity)
        data = dict(plan=stamp, code=plan["code"], binding=binding, number=number,
                    questions=plan["batches"][number-1], identity=key(identity))
        seal = freeze(folder/"seal.json",data)
        print("shard",number,"seal",seal,flush=True)
        allowed = {i["edition"]:i for i in items}
        original = theory_matrix.trial
        def trial(q,generation,books,perms,request,watch,graph,vector,reverse):
            qid = key(["trial-2",q])
            valid(generation==g and books==items and perms==access and qid in batches[number-1],"scope")
            current()
            row = original(q,g,books,perms,request,watch,graph,vector,reverse)
            audit = []
            with patch.object(route_documents,"admit",partial(route_budget.admit,audit=audit.append)):
                extra = supplement(q,row,active["197"],admin,g,access,allowed,current)
            valid(key(extra["offers"])==expected[qid]["197"],"offers changed")
            # Even losing offers need anchors for later diagnosis of early exclusions.
            missing = [o["document"] for o in extra["offers"] if o["document"] not in row["refs"]]
            if missing:
                row["refs"].update(verified(g,missing,access,allowed,watch))
            row["route"] = dict(extra,accounting=audit)
            budget.measure(1,"query")
            return row
        cwd = Path.cwd()
        try:
            with patch.object(theory_matrix,"trial",trial), patch.multiple(
                    driver,ROOT=folder,pin=pin,locked=lambda name,sig:locked(folder/name,sig)):
                third.retrieve(check,monitor,data,seal)
            current()
        finally:
            os.chdir(cwd)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("mode",choices=("replay","online"))
    cli.add_argument("plan")
    cli.add_argument("--binding")
    cli.add_argument("--number",type=int,choices=(1,2))
    args = cli.parse_args()
    if args.mode=="online":
        if not args.binding or not args.number:
            cli.error("online requires --binding and --number")
        safe(lambda:run(args.plan,args.binding,args.number))
    else:
        safe(lambda:guarded("scholar-replay",lambda check,store:replay(check,store,args.plan)))

"""Preregister identical sources for reranking and optional reading. Private, serial CLI only."""
from argparse import ArgumentParser
from contextlib import contextmanager
from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
import os
from pathlib import Path
from time import sleep
from unittest.mock import patch

from scholar import companion_reading, current_routes, edition_review as review, edition_trial as trial
from scholar.edition_trial import BASE, SHA, canonical, desk, first, freeze, key, locked, session, sha, valid

PREVIOUS = trial.ROOT
SECOND = "3c039b391c5f3207ee1fd6c079eb12acb35339d1e5c99e3db71fa2f0d5af21b1"
ROOT = BASE/"scholar-trial-3"
SOURCE = BASE/"scholar-source-3"
INPUTS = {"prompts.tsv":"c9764e5818a5d6cdd81b25ba195601f94b71e517250c6736fd3d6f3480e2eecf",
          "parallels.tsv":"0b4e7dd0b18a9f45922da8815082532a3148fc6bea7600833e20ea37eb89fb22"}
RULE = dict(trial.RULE, version="scholar-3", inputs=INPUTS, excluded=567,
            comparison="unchanged C top20 vs D2 top20 on identical readings, offers and revisions",
            companion="secondary only, at most 8 direct seeds from same offers, all associated evidence",
            cost="separate extra originals, delivered characters and elapsed ms, no model calls",
            scoring="no optional evidence in top20 metrics, no automatic answers or influence claims")


def pin(check):
    research = first.ST/"api/catalog/services/research"
    files = [Path(__file__), *(Path(m.__file__) for m in (
        trial, review, companion_reading, current_routes, review.desk_packet, review.outside,
        review.diagnostics)), research/"result_readings.py", research/"reading_candidates.py",
        Path(__file__).with_name("exit_coverage.py")]
    return key([RULE, trial.PRIOR, SECOND, first.pin(check), [sha(p) for p in files]])


@contextmanager
def study():
    # Scope the old CLI's file handles and constants to this process only.
    with patch.multiple(trial, ROOT=ROOT, RULE=RULE, pin=pin), patch.object(review,"ROOT",ROOT):
        yield


def exclusions(check, items):
    prior = first.previous(items)
    for root, stamp in ((first.ROOT,trial.PRIOR),(PREVIOUS,SECOND)):
        record = locked(root/"plan.json",stamp)
        valid(len(record["batches"])==2, "wrong_prior_plan")
        for n, digest in enumerate(record["batches"],1):
            check()
            batch = locked(root/str(n)/"queries.json",digest)
            valid(len(batch)==24 and all(k==key(["trial-2",q]) for k,q in batch.items()), "changed_prior")
            prior.extend(canonical(q) for q in batch.values())
    valid(len(prior)==len(set(prior))==RULE["excluded"], "wrong_exclusions")
    return prior


def read_inputs():
    desk.verify_directory(SOURCE)
    for name, digest in INPUTS.items():
        path = SOURCE/name
        valid(not path.is_symlink() and path.is_file() and not path.stat().st_mode & 0o077, "private_input")
        raw = path.read_bytes()
        valid(sha256(raw).hexdigest()==digest,"changed_input")
        yield raw.decode("utf-8")


def seal(check, store, locator):
    from d2_work import shelf
    items,_,current = shelf(check)
    receipt = store.get(locator)
    valid(key(receipt)==locator and receipt["kind"]=="quotation_check_only"
          and receipt["reader_denied"] is True and receipt["models"]==0
          and receipt["academic_acceptance"] is None, "wrong_locator")
    identity = receipt["identity"]
    valid(identity["code"][0]==sha(Path(current_routes.__file__)) and identity["counts"]["editions"]==58
          and identity["publication"] is False, "changed_locator")
    trial.heads(identity)
    prior = exclusions(check,items)
    batches, labels = trial.prepare_questions(*read_inputs(),prior,items)
    code = pin(check)
    current()
    ROOT.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT)
    hashes = []
    for n,batch in enumerate(batches,1):
        folder = ROOT/str(n)
        folder.mkdir(mode=0o700,exist_ok=True)
        desk.verify_directory(folder)
        hashes.append(freeze(folder/"queries.json",batch))
    plan = dict(protocol=RULE,code=code,scope=SHA,locator=locator,identity=key(identity),
                source=identity["source"],batches=hashes,exclusions=key(sorted(prior)),
                labels=freeze(ROOT/"hypotheses.json",labels))
    current()
    trial.heads(identity)
    print("sealed",freeze(ROOT/"plan.json",plan),len(prior),flush=True)


def qualify_question(view, graph, engine, q, expected):
    from catalog.services.retrieval.route_search import tokens
    offers = view.suggest(q,view.scope,view.generation,limit=8)
    valid(key([asdict(o) for o in offers])==expected, "different_offers")
    # No simulated top20. This is the full envelope before removing C's existing hits.
    reply = engine.companion({},q)
    companion_reading.inspect(view,graph,{},engine.resolve({}),reply,tokens(q))
    direct = [o.excerpt for o in offers if o.link is None and o.via==o.excerpt]
    valid([pid for pid in direct if pid in reply["suggested"]]==reply["suggested"], "wrong_seed_order")
    return reply


def qualify(check, store, stamp, binding):
    from catalog.services.research.result_readings import ResultReadings
    plan,batches = trial.open_plan(check,stamp)
    expected = trial.attest(plan,stamp,binding,batches)
    g,admin,_,_,view,current,identity,_,_,graph = current_routes.prepare(
        check,store,plan["source"],with_graph=True)
    valid(key(identity)==plan["identity"],"different_routes")
    engine = ResultReadings(admin,g,view,graph,check)
    proofs = {}
    for qid,q in (batches[0]|batches[1]).items():
        check()
        proofs[qid] = key(qualify_question(view,graph,engine,q,expected[qid]))
        if len(proofs)%4==0:
            current()
            print("checked",len(proofs),flush=True)
    current()
    valid(len(proofs)==48 and plan["code"]==pin(check) and current_routes.fingerprint(view)==identity["routes"],
          "changed_readings")
    data = dict(plan=stamp,binding=binding,identity=plan["identity"],proofs=proofs)
    print("qualified",freeze(ROOT/"companion.json",data),flush=True)


def paired(check, stamp, binding, digest):
    plan,batches = trial.open_plan(check,stamp)
    expected = trial.attest(plan,stamp,binding,batches)
    data = locked(ROOT/"companion.json",digest)
    valid(data["plan"]==stamp and data["identity"]==plan["identity"] and data["binding"]==binding
          and data["proofs"].keys()==expected.keys() and len(expected)==48
          and all(isinstance(h,str) and len(h)==64 and set(h)<=set("0123456789abcdef")
                  for h in data["proofs"].values()),"wrong_companion")
    return plan,batches,expected,data["proofs"]

def check_subset(full, reply, primary, hits):
    """Only suppress already covered seeds/drafts. Never silently strip their counterevidence."""
    from catalog.services.retrieval.parallel_reading import included
    attached = {u["unit"] for u in primary["units"]}
    available = {e["excerpt"] for u in full["units"] if u["unit"] not in attached for e in u["evidence"]}
    remaining = [p for p in full["suggested"] if p in available and
                 not any(included(full["originals"][p],loc) for loc in hits.values())]
    valid(remaining==reply["suggested"], "changed_seeds")
    wanted = {u["unit"]:u["version"] for u in full["units"]
              if u["unit"] not in attached and any(e["excerpt"] in remaining for e in u["evidence"])}
    valid({u["unit"]:u["version"] for u in reply["units"]}==wanted
          and all(full["originals"].get(pid)==ref for pid,ref in reply["originals"].items()),"different_draft")


def analyze(check, store, args):
    from collections import Counter
    from time import monotonic
    from catalog.services.discovery_projection import verify_generation_index
    from catalog.services.research.result_readings import ResultReadings
    from catalog.services.retrieval.route_search import tokens
    from matched_shelf import verified
    from readonly import g
    from scholar import exit_coverage as cv

    plan,batches,expected,proofs = paired(check,args.plan,args.binding,args.companion)
    index = verify_generation_index(g)
    entries = review.complete(plan,args.plan,args.binding,batches,args.results,index)
    generation,admin,items,access,view,current,identity,_,_,graph = current_routes.prepare(
        check,store,plan["source"],with_graph=True)
    valid(generation==g and key(identity)==plan["identity"],"different_routes")
    engine = ResultReadings(admin,g,view,graph,check)
    allowed = {item["edition"]:item for item in items}
    prompts = batches[0]|batches[1]
    totals,elapsed,details = Counter(),[],{}
    for qid,(handle,sig,seal) in entries.items():
        check()
        row = store.get(handle)
        valid(key(row)==sig and row["seal"]==seal and row["query"]==qid,"changed_result")
        arms,traces = review.stages(row,expected[qid])
        head,deep,pool = arms["C"],arms["D2"],traces["D2"][1]
        ids = list(dict.fromkeys([*head,*deep,*pool]))
        refs = verified(g,ids,access,allowed,check)
        valid(refs.keys()==set(ids) and all(refs[d]==row["refs"][d] for d in ids),"changed_reference")
        q = prompts[qid]
        full = qualify_question(view,graph,engine,q,expected[qid])
        valid(key(full)==proofs[qid],"changed_envelope")
        hits = {doc:refs[doc] for doc in head}
        original = key([head,hits])
        primary = engine.resolve(hits)
        start = monotonic()
        reply = engine.companion(hits,q)
        elapsed.append(round((monotonic()-start)*1000,2))
        valid(list(hits)==head and original==key([head,hits]),"displaced")
        counts = companion_reading.inspect(view,graph,hits,primary,reply,tokens(q))
        check_subset(full,reply,primary,hits)
        added = cv.intervals(reply["originals"].values(),proofs=True)
        prior = cv.intervals(primary["originals"].values(),proofs=True)
        new = cv.subtract(cv.subtract(added,cv.intervals(hits.values())),prior)
        outside = cv.subtract(new,cv.intervals(refs[d] for d in deep))
        counts.update(unchanged=len(head),optional_points=cv.length(added),
                      new_points=cv.length(new),outside_both=cv.length(outside))
        # The C supplement cannot count as a recovery of D2's own ranking losses.
        exits = cv.compare(refs,head,pool,deep,())
        counts.update({k:exits[k] for k in ("before_points","final_points","lost_points","added_points",
                                           "early_points","late_points","early_windows","late_windows")})
        totals.update(counts)
        details[qid] = dict(order=original,reply=key(reply),counts=dict(counts))
        if len(details)%4==0:
            current()
            valid(verify_generation_index(g)==index,"index_moved")
    current()
    valid(len(details)==48 and plan["code"]==pin(check) and current_routes.fingerprint(view)==identity["routes"],
          "incomplete_review")
    data = dict(plan=args.plan,binding=args.binding,companion=args.companion,results=args.results,
                details=details,counts=dict(totals),extra_model_calls=0,academic_scores=None,publication=False)
    # Replaying can change timing, never change a sealed count or silently overwrite it.
    stamp = freeze(ROOT/"comparison.json",data)
    print("comparison",stamp,dict(totals),flush=True)
    print("optional_ms",review.summary(elapsed),flush=True)
    review.audit(check,store,args)


class ModelProbe(trial.StrictProbe):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.limit = min(self.limit,Decimal("3470.38"))


def reserve(check, sample, pause, enough, wait=sleep):
    for _ in range(8):
        check()
        reason = pause()
        if reason or not enough(sample({})):
            raise InterruptedError(reason or "headroom")
        wait(1)
    check()


def retrieve(args):
    from books.argument_length import room_for_model
    from books.shelf_session import scheduled_pause
    from resource_cycle import host
    from d2_third import driver
    desk.verify_directory(ROOT)
    probe = ModelProbe()
    try:
        with session.TrialGuard(ROOT,"scholar-3",read=probe.read) as monitor:
            paired(monitor.check,args.plan,args.binding,args.companion)
            # Recheck at each four-question batch, even on a resumed shard.
            original = driver.engine
            def guarded(prior,check,guard):
                reserve(check,host.sample,scheduled_pause,room_for_model)
                return original(prior,check,guard)
            with patch.object(driver,"engine",guarded):
                trial.retrieve(monitor,args.plan,args.binding,args.number)
    except InterruptedError as exc:
        event = dict(step="scholar-3",number=args.number,pressure=probe.pressure,swap_mib=str(probe.used),
                     limit_mib=str(probe.limit),reason=probe.reason or str(exc) or "idle_or_budget")
        desk.append(BASE,"context-session.deferred.jsonl",event)
        print("deferred",event,flush=True)
        raise


def run(args):
    os.umask(0o077)
    with study(), patch.object(session,"Probe",trial.StrictProbe):
        if args.mode=="retrieve":
            return retrieve(args)
        def work(check,store):
            if args.mode=="seal":
                return seal(check,store,args.locator)
            if args.mode=="bind":
                return trial.bind(check,store,args.plan)
            if args.mode=="qualify":
                return qualify(check,store,args.plan,args.binding)
            return analyze(check,store,args)
        session.protected("scholar-3-"+args.mode,False,work)


if __name__=="__main__":
    parser = ArgumentParser()
    modes = parser.add_subparsers(dest="mode",required=True)
    modes.add_parser("seal").add_argument("locator")
    for mode in ("bind","qualify","retrieve","compare"):
        cmd = modes.add_parser(mode)
        cmd.add_argument("plan")
        if mode!="bind":
            cmd.add_argument("binding")
        if mode in ("retrieve","compare"):
            cmd.add_argument("companion")
        if mode=="retrieve":
            cmd.add_argument("number",type=int,choices=(1,2))
        if mode=="compare":
            cmd.add_argument("results",nargs=2)
    session.safe(lambda:run(parser.parse_args()))

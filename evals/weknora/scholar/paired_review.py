"""Reopen only sealed rankings. Keep the separate original-reading panel out of all top-20 scores."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from scholar import edition_grade as panel, paired_trial as study
from scholar.edition_trial import desk, freeze, key, locked, session, sha, valid

PLAN = "39ed4ff7250a8db6a729120497807fe6503b69c335665eef48cfa82baecabf3f"
BINDING = "2c0fc8ee75ceb0f701bc5e4c34a07625fc5467911fd754ca2fe3d993508c76ad"
COMPANION = "d50b796ce17d5d65ab8f892e83632fb786506b24df70d023a9c44dcb753bfb09"
# Earlier paired observations supply a distinct, already opened engineering check only.
PILOT = "85b80acd2fe82395bffffc04e4816130b33771ac0aa2dd343294e5efc0b7cc57"
POLICY = "original-reading-review-v1"


def validate(source, comparison, qids):
    valid(source["plan"]==comparison["plan"]==PLAN and source["binding"]==comparison["binding"]==BINDING
          and comparison["companion"]==COMPANION and len(source["results"])==len(set(source["results"]))==2
          and source["results"]==comparison["results"] and comparison["details"].keys()==qids
          and len(qids)==48 and comparison["academic_scores"] is source["academic_scores"] is None
          and comparison["publication"] is False and comparison["extra_model_calls"]==0,
          "different_comparison")
    sums = Counter()
    for detail in comparison["details"].values():
        counts = detail["counts"]
        valid(counts["questions"]==1 and 0<=counts["unchanged"]<=20 and
              0<=counts["outside_both"]<=counts["new_points"]<=counts["optional_points"]
              and counts["early_points"]+counts["late_points"]==counts["lost_points"]
              and counts["before_points"]+counts["added_points"]==counts["final_points"]+counts["lost_points"],
              "invalid_accounting")
        sums.update(counts)
    valid(dict(sums)==comparison["counts"],"wrong_totals")


def read_comparison(exposure, comparison):
    root = study.ROOT
    desk.verify_directory(root)
    for n in ("1","2"):
        desk.verify_directory(root/n)
        valid(all((root/n/f).is_file() for f in ("seal.json","results.json")), "both_shards_required")
    source = locked(root/"exposure.json",exposure)
    data = locked(root/"comparison.json",comparison)
    plan = locked(root/"plan.json",PLAN)
    batches = [locked(root/str(n)/"queries.json",s) for n,s in enumerate(plan["batches"],1)]
    expected = study.trial.attest(plan,PLAN,BINDING,batches)
    validate(source,data,expected.keys())
    companion = locked(root/"companion.json",COMPANION)
    valid(companion["plan"]==PLAN and companion["binding"]==BINDING
          and companion["identity"]==plan["identity"] and companion["proofs"].keys()==expected.keys(),
          "wrong_envelope")
    for name, field in (("desk","desk"), ("outside","outside"), ("outside-draw","sampling")):
        locked(root/(name+".json"),source[field])
    return data


def pages(ref):
    return [[s["page_number"],s["start"],s["end"]] for s in ref["segments"]]


def reading_ticket(seal, qid, scope, hits, deep, primary, extra):
    """Mix exact excerpts attached to the main results and to optional drafts. Hide the route."""
    from scholar import exit_coverage as cv

    assessment = key([POLICY,seal,qid])
    prior, later = primary["originals"],extra["originals"]
    valid(set(extra["suggested"])<=later.keys() and
          all(prior[p]==later[p] for p in prior.keys() & later.keys()),"changed_excerpt")
    ranked = cv.intervals(hits.values())
    other = cv.intervals(deep.values())
    attached = cv.intervals(prior.values(),proofs=True)
    def more(refs):
        added = cv.intervals(refs,proofs=True)
        return cv.subtract(cv.subtract(added,ranked),attached)
    novel = more(later.values())
    totals = dict(new_points=cv.length(novel),outside_both=cv.length(cv.subtract(novel,other)))
    candidates,private = [],{}
    for pid,ref in (prior|later).items():
        uid = key([assessment,pid])
        valid(scope.get(ref["edition"])==ref["revision"] and ref["id"]==pid,"wrong_source")
        n = cv.length(more([ref]))
        size = cv.length(cv.intervals([ref],proofs=True))
        # A partly new quotation cannot prove that its new words answer the question.
        private[uid] = dict(seed=pid in extra["suggested"],attached=pid in prior,optional=pid in later,
                            added="whole" if n==size else "part" if n else "none")
        candidates.append(dict(id=uid,edition=ref["edition"],revision=ref["rev"],asset=ref["asset"],
                               segments=pages(ref),page_source=ref,source_revision=ref["revision"],
                               role=None,source=None,adjudicated=False))
    return (dict(question=qid,assessment=assessment,candidates=sorted(candidates,key=lambda c:c["id"])),
            private,totals)


def assemble(store, data, reopened, origin, pilot):
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research.result_readings import ResultReadings
    from catalog.services.retrieval.route_search import tokens

    _,plan,pool,records,_,_,_,items,access,live,watch,budget = reopened
    after = data["source"]["source"] if pilot else plan["source"]
    g,admin,books,permissions,view,current,identity,_,_,graph = study.current_routes.prepare(
        watch,store,after,with_graph=True)
    valid(books==items and permissions==access and
          (data["source"]==identity if pilot else key(identity)==plan["identity"]),"wrong_material")
    scope = {i["edition"]:i["revision"] for i in items}
    prompts = pool["questions"]
    valid(prompts.keys()==records.keys()==data["details"].keys() and len(prompts)==48 and len(scope)==58,
          "wrong_scope")
    engine = ResultReadings(admin,g,view,graph,watch)
    seal = key([POLICY,origin,pool["stamp"],key(identity)])
    panels,groups,by_book = [],{},defaultdict(dict)
    counts = Counter()
    for qid,record in records.items():
        watch()
        q = prompts[qid]
        def sources(arm):
            return {doc:record["refs"][doc] for doc in record["arms"][arm]}
        hits = sources("C")
        row = data["details"][qid]
        before = key([list(hits),hits])
        valid((key(hits) if pilot else before)==row["order"],"main_results_changed")
        primary = engine.resolve(hits)
        reply = engine.companion(hits,q)
        valid(key(reply)==row["reply"] and before==key([list(hits),hits]),"companion_changed")
        seen = study.companion_reading.inspect(view,graph,hits,primary,reply,tokens(q))
        card,hidden,points = reading_ticket(seal,qid,scope,hits,sources("D2"),primary,reply)
        valid(all(row["counts"][k]==v for k,v in (dict(seen)|points).items()),"different_evidence")
        valid(not groups.keys() & hidden.keys(),"repeated_id")
        panels.append(card)
        groups.update(hidden)
        for c in card["candidates"]:
            ref = c["page_source"]
            valid(by_book[c["edition"]].setdefault(ref["id"],ref)==ref,"different_source")
        counts.update(questions=1,nonempty=int(bool(hidden)),candidates=len(hidden),
                      optional=len(reply["originals"]),attached=len(primary["originals"]),
                      shared=len(primary["originals"].keys() & reply["originals"].keys()),**points)
        if len(panels)%4==0:
            live()
            current()
            budget.measure(len(panels),"reading-panel")
            print("attached",len(panels),flush=True)
    for item in items:
        ed = item["edition"]
        if ed not in by_book:
            continue
        current()
        book = authorized_volume(item,access,watch,raw_only=True)
        for ref in by_book[ed].values():
            watch()
            pieces = book.verify(ref)
            counts.update(distinct=1,segments=len(pieces),characters=sum(map(len,pieces)))
        del book
    current()
    live()
    valid(study.current_routes.fingerprint(view)==identity["routes"] and len(groups)==counts["candidates"]
          and counts["candidates"]==counts["optional"]+counts["attached"]-counts["shared"],"drift")
    packet = dict(scope=scope,prompts=prompts,items=sorted(panels,key=lambda c:c["assessment"]))
    return packet,groups,dict(counts),current


def work(check, store, args):
    pilot = args.mode=="pilot"
    if pilot:
        data = store.get(PILOT)
        valid(key(data)==PILOT and data["publication"] is False and data["academic_acceptance"] is None
              and data["models"]==data["reranks"]==0,"wrong_pilot")
        root,exposure,origin = study.PREVIOUS,panel.EXPOSURE,PILOT
    else:
        root,exposure,origin = study.ROOT,args.exposure,args.comparison
        data = read_comparison(exposure,origin)

    with patch.multiple(panel,ROOT=root,EXPOSURE=exposure):
        if args.mode=="grade":
            # The main arm has its own adjudicated packet. It never accepts reading-panel votes.
            return panel.run(check,store,args.judgments)
        before = [sha(Path(m)) for m in (__file__,panel.__file__,study.__file__)]
        opened = panel.reopen(check,store)
        *_,live,_,_ = opened
        packet,groups,counts,current = assemble(store,data,opened,origin,pilot)
        valid(before==[sha(Path(m)) for m in (__file__,panel.__file__,study.__file__)],"changed_code")
        current()
        live()
        path = root/("reading-"+origin+".json")
        stamp = freeze(path,packet)
        valid(locked(path,stamp)==packet and path.stat().st_size<=6_000_000,"invalid_panel")
        receipt = dict(policy=POLICY,pilot=pilot,exposure=exposure,origin=origin,packet=stamp,
                       groups=groups,counts=counts,code=before,academic_scores=None,publication=False)
        current()
        opened[9]()
        handle = key(receipt)
        store.put(handle,receipt)
        valid(store.get(handle)==receipt,"lost_receipt")
        print("reading-packet",stamp,"receipt",handle,counts,flush=True)


def run(args):
    from contextlib import nullcontext
    with (nullcontext() if args.mode=="pilot" else study.study()), patch.object(session,"Probe",study.trial.StrictProbe):
        session.protected("scholar-reading-"+args.mode,False,lambda check,store:work(check,store,args))


if __name__=="__main__":
    cli = ArgumentParser()
    modes = cli.add_subparsers(dest="mode",required=True)
    modes.add_parser("pilot")
    for name in ("prepare","grade"):
        cmd = modes.add_parser(name)
        cmd.add_argument("exposure")
        cmd.add_argument("comparison")
        if name=="grade":
            cmd.add_argument("--judgments")
    session.safe(lambda:run(cli.parse_args()))

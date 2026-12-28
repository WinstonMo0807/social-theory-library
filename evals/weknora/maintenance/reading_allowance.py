"""Isolated output allowance trial on completed, previously split ranges only.

Do not pass a trial reply to the ordinary reader or promote its claims. A plan
contains identifiers and counters only. Each command can send at most four
requests under the existing library model, pressure and foreground guards.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import re
from unittest.mock import patch

from books import shelf_session
from contexts import session, preflight
from d2_discourse_plan import key, sha, valid
from d2_ordered_read import MODEL, Reader
from d2_scholar_trial import limited
from maintenance import reading_sizes as sizes

TRIAL = "isolated-allowance-1"
LIMIT = 1200
# Saved before the automatic reader could move beyond the 29th round.
BASELINE = "eda1ac2267e273cb147f854414de3da6e03b0e8910d132b28f9c7229d754a5e6"


def disjoint(attempts):
    """Charge nested failures to their outermost failed request, never twice."""
    cases, used = [], set()
    for row in sorted(attempts,key=lambda r:(r["packet"],r["a"],-r["b"])):
        if row["complete"]:
            continue
        family = [x for x in attempts if row["packet"] == x["packet"]
                  and row["a"] <= x["a"] < x["b"] <= row["b"]]
        ids = {x["handle"] for x in family}
        if row["handle"] in used:
            valid(ids <= used, "overlap")
            continue
        valid(len(ids)==len(family) and not used.intersection(ids) and row["b"]-row["a"]>1
              and row["recovered"], "not_a_completed_split")
        leaves = sorted((x["a"],x["b"]) for x in family if x["complete"])
        valid(leaves and leaves[0][0]==row["a"] and leaves[-1][1]==row["b"]
              and all(x[1]==y[0] for x,y in zip(leaves,leaves[1:])), "unmeasured_part")
        used.update(ids)
        cases.append(dict(original=row["handle"], packet=row["packet"], a=row["a"], b=row["b"],
                          attempts=len(ids), original_ms=sum(x["ms"] for x in family),
                          original_tokens=sum(x["tokens"] for x in family)))
    return cases


def describe(records):
    """Link coverage is not semantic equivalence. Preserve voice, role and scope for review."""
    entries = [e for r in records for e in r["entries"]]
    uses = {(p["ref"]["id"],p["role"]) for e in entries for p in e["selected"]}
    return dict(sentences=sum(len(r["coverage"]) for r in records),
                holds=sum(len(r["holds"]) for r in records),drafts=len(entries),
                missing_scope=sum(not e["unit"]["scope"].strip() for e in entries),
                voices=dict(Counter(e["unit"]["suggested_voice"] for e in entries)),
                uses=sorted([list(pair) for pair in uses]), records=[r["id"] for r in records])


def proposal(oc,book,rows,packet,a,b):
    original, prompt, body, schema, limit = oc.request(book,rows,a,b,MODEL)
    valid(limit == 770 and a+1<b and packet.start<=a<b<=packet.stop,"not_standard")
    fresh = oc.cr.rv.call(book,MODEL,[TRIAL,original,packet.receipt],prompt,body,schema,LIMIT)
    valid(fresh[0]!=original and fresh[1:4]==(prompt,body,schema) and fresh[4]==LIMIT,"changed_content")
    return fresh


def validate_answer(oc,book,rows,packet,a,b,new,answer):
    # Keep the real new input identity throughout binding. No relabeling as the 770-token request.
    valid(proposal(oc,book,rows,packet,a,b)==new,"changed_request")
    def only(bk, lines, start, stop, model):
        valid(bk is book and lines is rows and (start,stop,model)==(a,b,MODEL),"other_request")
        return new
    with patch.object(oc,"request",only):
        record = oc.bind(book,rows,packet,a,b,MODEL,answer)
    source = record["source"]
    valid(source["input"]==new[0] and source["response"]==key(answer)
          and source["approval"]=="unreviewed" and source["speaker_verified"] is False
          and source["publication_eligible"] is False and source["retrieval_eligible"] is False,
          "invalid_output")
    return record


def pair_with_baseline(fetch, plan):
    """The program can advance. The registered intervals, all evidence and every request cannot."""
    original = fetch(BASELINE)
    old, new = fetch(original["intervals"]), fetch(plan["intervals"])
    valid(old["code"]==original["code"][0] and new["code"]==plan["code"][0]
          and key(dict(new,code=old["code"]))==original["intervals"]
          and old["costs"]==original["costs"] and original["code"][1:-1]==plan["code"][1:-1],
          "different_intervals")
    valid(key(dict(plan,code=original["code"],intervals=original["intervals"]))==BASELINE,
          "changed_sample")
    return dict(plan,baseline=BASELINE)


def prepare(check,store,stamp,*,follow=False):
    from catalog.services.retrieval import ordered_compilation as oc
    from catalog.services.research import compilation_receipts as receipts
    import d2_discourse, d2_choice_run, theory_local
    attempts, live = [], {}
    def capture(book,rows,packet,a,b,level,timing,complete,recovered,records):
        check()
        valid(level != "retry" and timing["model"]==MODEL, "not_standard")
        handle = oc.request(book,rows,a,b,MODEL)[0]
        attempts.append(dict(handle=handle,packet=packet.handle,a=a,b=b,ms=timing["ms"],
                             tokens=timing["prompt"]+timing["generated"],complete=complete,recovered=recovered))
        if not complete:
            valid(recovered and timing["stop"]=="length" and timing["generated"]==770
                  and timing["prompt"]+LIMIT<3072 and handle not in live, "not_output_bound")
            prior = [r for r in records if r["source"]["initial"]==packet.handle
                     and a <= r["start"] < r["stop"] <= b]
            live[handle] = (book,rows,packet,a,b,prior)
    audit, report, current = sizes.run(check,store,stamp,visit=capture,follow=follow)
    cases = disjoint(attempts)
    valid(cases and len(live)==report["total"]["clipped"],"wrong_count")
    for case in cases:
        book,rows,packet,a,b,prior = live[case["original"]]
        new = proposal(oc,book,rows,packet,a,b)
        baseline = describe(prior)
        valid(baseline["sentences"]==b-a and not store.get(receipts.private_key(new[0]))
              and all(r["source"]["model"]==MODEL for r in prior), "unexpected_candidate")
        case.update(candidate=new[0],baseline=baseline)
    current()
    plan = dict(trial=TRIAL, costs=stamp, intervals=audit, model=MODEL, limit=LIMIT, cases=cases,
                code=[sha(Path(module.__file__)) for module in (
                    sizes,sizes.costs,oc,oc.cr.rv,preflight,shelf_session,d2_discourse,d2_choice_run,
                    theory_local)] + [sha(Path(__file__))],
                publication=False, academic_acceptance=None, selected="prior_length_failures_only")
    if follow:
        plan = pair_with_baseline(sizes.compile_book.fetcher(store),plan)
    return plan,live,current


def examine(reader,store,scope,req,allow):
    handle = req[0]
    marker = key([TRIAL,"usage",handle])
    usage = store.get(marker)
    answer = store.get(handle)
    if usage is not None:
        valid(usage["request"]==handle and usage["status"] in ("incomplete","saved")
              and (usage["status"]=="saved")==bool(answer)
              and usage["response"]==(key(answer) if answer else None),"inconsistent_attempt")
        return answer,usage
    if answer is not None:
        # Never spend another call to replace a missing metering receipt.
        return answer,dict(request=handle,status="saved",response=key(answer),cost=None)
    if not allow or reader.calls>=reader.maximum:
        return None,None
    scope()
    local = reader.chapter_budget
    local.before_request(reader.calls)
    before = reader.model.usage.copy() if reader.model is not None else Counter()
    try:
        answer = reader.ask(TRIAL,*req[:4],scope,req[4])
        valid(answer and store.get(handle)==answer, "not_saved")
    except ValueError as exc:
        if str(exc)!="incomplete generation":
            raise
        answer = None
    charge = reader.model.usage-before
    valid(charge["calls"]==1 and charge["tokens"]>0 and charge["ms"]>0,"missing_usage")
    usage = dict(request=handle,status="saved" if answer else "incomplete",
                 response=key(answer) if answer else None,cost=dict(charge))
    store.put(marker,usage)
    valid(store.get(marker)==usage,"lost_usage")
    local.after_receipt(reader.calls)
    return answer,usage


def run(check,store,args):
    from catalog.services.retrieval import ordered_compilation as oc
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    valid(re.fullmatch("[0-9a-f]{64}",args.costs) and (args.plan or not args.generate),"plan_required")
    plan,live,current = prepare(check,store,args.costs,follow=args.follow)
    uid = key(plan)
    if not args.plan:
        store.put(uid,plan)
        valid(store.get(uid)==plan,"unregistered")
        current()
        print("plan",uid,"intervals",plan["intervals"],"cases",len(plan["cases"]),
              "attempts",sum(x["attempts"] for x in plan["cases"]),
              "sentences",sum(x["b"]-x["a"] for x in plan["cases"]),
              "tokens",sum(x["original_tokens"] for x in plan["cases"]),
              "ms",sum(x["original_ms"] for x in plan["cases"]))
        return
    valid(args.plan==uid and store.get(uid)==plan,"changed_plan")
    watch,budget = limited(store,check)
    def protect():
        watch()
        reason = shelf_session.scheduled_pause()
        if reason or not preflight.continuity():
            raise InterruptedError(reason or "continuity")
    def scope():
        protect()
        current()
    def admit(calls):
        preflight.before_stream(calls,watch,shelf_session.scheduled_pause,preflight.continuity,
                                inactive,resident,MODEL)
    scope()
    if args.generate:
        admit(1)
    reader = Reader(watch,store,int(args.generate))
    reader.chapter_budget = shelf_session.BatchBudget(budget,session.pressure_level,protect,admit)
    details = []
    counts = Counter()
    try:
        for case in plan["cases"]:
            scope()
            book,rows,packet,a,b,_ = live[case["original"]]
            req = proposal(oc,book,rows,packet,a,b)
            valid(req[0]==case["candidate"],"other_case")
            answer,usage = examine(reader,store,scope,req,args.generate)
            if usage is None:
                continue
            counts["attempted"] += 1
            linked = None
            if answer is not None:
                summary = validate_answer(oc,book,rows,packet,a,b,req,answer)
                linked = describe([summary])
                valid(linked["sentences"]==b-a,"missing_sentences")
                before = {tuple(t) for t in case["baseline"]["uses"]}
                after = {tuple(t) for t in linked["uses"]}
                counts.update(bound=1,unchanged=len(before & after),absent=len(before-after),
                              added=len(after-before),holds=linked["holds"])
            if usage["cost"] is None:
                counts["unmetered"] += 1
            else:
                counts.update(measured_ms=usage["cost"]["ms"],tokens=usage["cost"]["tokens"])
            details.append(dict(usage=usage,observed=linked))
    finally:
        reader.finish()
    scope()
    pending = len(plan["cases"])-len(details)
    report = dict(plan=uid,details=details,pending=pending,counts=counts,publication=False,
                  academic_acceptance=None)
    stamp = key(report)
    store.put(stamp,report)
    valid(store.get(stamp)==report,"incomplete_receipt")
    scope()
    print("checked",stamp,"pending",pending,"new_calls",reader.calls,dict(counts))


if __name__ == "__main__":
    parser=ArgumentParser()
    parser.add_argument("--costs",required=True)
    parser.add_argument("--plan")
    parser.add_argument("--follow",action="store_true",
                        help="Revalidate the registered 29-round sample against its current complete successor.")
    parser.add_argument("--generate",action="store_true")
    args=parser.parse_args()
    if args.generate and not args.plan:
        parser.error("register the trial first")
    preflight.main(args.generate)
    session.safe(lambda:session.protected("output-allowance",args.generate,
        lambda check,store:run(check,store,args)))

"""Private adjacent-sentence comparison. Reopen original inputs before every batch."""
from argparse import ArgumentParser
from collections import Counter
import fcntl
from pathlib import Path

from contexts import preflight, session
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_ordered_wiki import sources
from maintenance import reading_comparison as controls, reading_allowance as trial
from maintenance import stl_schedule as schedule


class AdjacentReader(trial.Reader):
    def ask(self, job, *args):
        return super().ask("adjacent-arguments",*args)


def open_shelf(check,store):
    import book_review_desk as ui
    from catalog.services.research import adjacent_arguments as aa, reading_register as rr
    from catalog.services.research import scan_dependencies as sd, scan_queue, reading_alternatives
    from catalog.services.research import compilation_receipts, reading_attribution
    from books import layout_impact

    items, access, _, _, preview, edits, withdrawn, fresh = sources(check)
    snapshot = ui.latest()
    source, receipt = ui.compilation(snapshot)
    head = desk.last(BASE/ui.book_review.STATUS)
    scan = desk.last(BASE/sd.STATUS)
    register = desk.last(BASE/rr.STATUS)
    scope = dict(source=source["checkpoint"],knowledge=head["checkpoint"],layout=scan["checkpoint"])
    report = rr.available(register,scope,ui.artifact)
    knowledge, layout = ui.artifact(scope["knowledge"]), ui.artifact(scope["layout"])
    valid(len(items)==58 and {v["edition"] for v in items}==receipt["books"].keys()
          and (report is None or report["index"].keys()==receipt["books"].keys())
          and receipt["origin"]["preview"]==preview and receipt["origin"]["edits"]==key(edits)
          and layout["code"]==layout_impact.programs(), "stale_inventory")
    ui.book_review.active(source,head,knowledge)
    visible = reading_alternatives.usable(knowledge,scan,layout,sd.VERSION,scan_queue.INDEX)
    code = [sha(Path(m.__file__)) for m in (aa, aa.ca, aa.ca.reading_passages, aa.pc, aa.reading_markers,
                                           reading_attribution, controls, trial, ui)] + [sha(Path(__file__))]
    common = dict(protocol=aa.VERSION, model=trial.MODEL, scope=scope, rules=rr.rules(),
                  register=register["checkpoint"] if report else None,
                  code=code, publication=False, retrieval=False, academic_acceptance=None)

    def current():
        check()
        fresh()
        valid(desk.last(BASE/ui.bc.STATUS)==source and desk.last(BASE/ui.book_review.STATUS)==head
              and desk.last(BASE/sd.STATUS)==scan and desk.last(BASE/rr.STATUS)==register, "changed_shelf")

    def load(n):
        current()
        item = items[n-1]
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        point = report["index"][ed] if report else None
        valid((point is None or point["part"]==key(part)) and part["edition"]==ed and part["ordinal"]==n
              and ui.artifact(part["queue"])["model"]==trial.MODEL, "different_volume")
        if not part["entry"]["bindings"]:
            valid((not report or not report["books"][ed].get("已二读")) and not part["summary"]["counts"]["second"],
                  "unaccounted_window")
            return None, {}, dict(tasks=[],held=[],covered=0)
        records = []
        view = ui.reopen(item,access,part,snapshot[1]["index"][ed],visible,check,records,nominate=True)
        # Same fallback as the Mac desk for an older register. Never change its live pointer.
        index = (ui.artifact(point["register"]) if point else
                 rr.collect(view.book,view.book.plan(check,780),part,records,ui.artifact,check))
        fetch = compilation_receipts.bound(ui.artifact,ui.artifact(part["entry"]["ledger"]),part["entry"])
        cases, held = aa.plan(view,part,index,records,layout["contexts"],fetch,check,withdrawn=withdrawn)
        prior = {p.refs[p.anchor]["id"]:p for p in aa.ca.windows(
            view,part,index,records,layout["contexts"],check)}
        tasks = []
        dependencies = {r["id"]:aa.context_reread.sources(view.book,r) for r in records}
        first = {r["id"]:r["source"]["initial"] for r in records}
        for stamp,(w,questions,deps) in cases.items():
            check()
            ids = [aa.ca.request(view.book,w,trial.MODEL,v)[0] for v in range(2)]
            valid(len(set(ids))==2 and not withdrawn.intersection(ids),"invalid_request")
            chapter = prior.get(w.refs[w.anchor]["id"])
            cover = chapter.key() if chapter and aa.covers(w,chapter) else None
            related = (aa.prior_reading(view.book,cases[stamp],chapter,trial.MODEL,store.get,
                                        dependencies,withdrawn=withdrawn) if cover else None)
            tasks.append(dict(window=stamp, inputs=ids, questions=questions, depends=key(sorted(deps)),
                              prior_center=bool(chapter),cover=cover,related=related,
                              first_passes=len({first[r] for r in w.packets})))
        current()
        return view.book,cases,dict(tasks=tasks,held=held,covered=len(records),index=key(index))

    return common,current,load,withdrawn


def register(current, load, common):
    counts, problems, books, inputs = Counter(),set(),{},set()
    shared = set()
    for n in range(1,59):
        book,jobs,summary = load(n)
        del book,jobs
        books[str(n)] = summary
        counts.update(books=1, read=bool(summary["covered"]), replies=summary["covered"],
                      selected=bool(summary["tasks"]))
        for task in summary["tasks"]:
            valid(inputs.isdisjoint(task["inputs"]), "overlapping_requests")
            inputs.update(task["inputs"])
            if task["cover"]:
                shared.add(task["cover"])
            counts.update(coverable=bool(task["cover"]), existing=bool(task["related"]))
            counts.update(windows=1, calls=len(task["inputs"]), distinct_first=task["first_passes"]>1,
                          new_center=not task["prior_center"], issues=len(task["questions"]))
            for uid,kind,_ in task["questions"]:
                problems.add(uid)
                counts[kind]+=1
        for _,reason in summary["held"]:
            counts["held_"+reason] += 1
    current()
    return dict(common,books=books,counts=dict(counts,unique=len(problems),chapters=len(shared)))


def read_pair(book, job, inputs, reader, store, scope, generate, withdrawn):
    from catalog.services.research import adjacent_arguments as aa
    answers, usage = [], []
    for v,handle in enumerate(inputs):
        reader.check()
        request = aa.ca.request(book,job[0],trial.MODEL,v)
        valid(handle==request[0] and handle not in withdrawn,"wrong_input")
        legacy = store.get(key(["argument-incomplete",handle]))
        if legacy is not None:
            valid(legacy==dict(input=handle,status="incomplete") and store.get(handle) is None,"bad_stop")
            return dict(state="incomplete",failed=handle,usage=usage)
        answer, charge = trial.examine(reader,store,scope,request,generate)
        if charge is None:
            return dict(state="pending",usage=usage)
        usage.append(charge)
        if answer is None:
            return dict(state="incomplete",failed=handle,usage=usage)
        aa.ca.validate(aa.ca.rv.reply(request,trial.MODEL,answer),request[3])
        answers.append(answer)
    result = aa.bind(book,job,trial.MODEL,answers,withdrawn=withdrawn)
    return dict(state="compared",usage=usage,result=result)


def run(check, store, stamp=None, *, generate=False):
    valid(not generate or stamp, "plan_required")
    if generate:
        controls.permit()
    watch,budget = trial.limited(store,check)
    common,current,load,withdrawn = open_shelf(watch,store)
    if not stamp:
        plan = register(current,load,common)
        stamp = key(plan)
        store.put(stamp,plan)
        valid(store.get(stamp)==plan,"lost_plan")
        current()
        print("registered",stamp,plan["counts"],flush=True)
        return stamp
    plan = store.get(stamp)
    valid(plan and key(plan)==stamp and all(plan[k]==v for k,v in common.items())
          and set(plan["books"])==set(map(str,range(1,59))), "replan_required")
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    pause = trial.shelf_session.scheduled_pause

    def scope():
        current()
        if generate:
            controls.permit()
        reason = pause()
        if reason or not preflight.continuity():
            raise InterruptedError(reason or "continuity")

    def admit(calls):
        preflight.before_stream(calls,watch,pause,preflight.continuity,inactive,resident,trial.MODEL)

    scope()
    if generate:
        admit(1)
    reader = AdjacentReader(watch,store,int(generate))
    reader.chapter_budget = trial.shelf_session.BatchBudget(budget,session.pressure_level,scope,admit)
    results, counts = {},Counter()
    try:
        for n in range(1,59):
            saved = plan["books"][str(n)]
            if not saved["tasks"]:
                continue
            book,cases,original = load(n)
            valid(original==saved, "replaced_sources")
            for task in saved["tasks"]:
                wk = task["window"]
                valid(wk not in results, "duplicate_work")
                # Keep a wider reading explicitly distinct. Never abandon a partial narrow pair.
                related = task["related"]
                pair = read_pair(book,cases[wk],task["inputs"],reader,store,scope,
                                 generate and not related,withdrawn)
                if related and pair["state"]=="pending":
                    if not pair["usage"]:
                        pair = dict(state="chapter_review",related=related,usage=[])
                    elif generate:
                        pair = read_pair(book,cases[wk],task["inputs"],reader,store,scope,True,withdrawn)
                results[wk] = pair
                counts[pair["state"]] += 1
                counts["receipts"] += len(pair["usage"])
                if generate and reader.calls>=reader.maximum:
                    break
            del book,cases
            if generate and reader.calls>=reader.maximum:
                break
    finally:
        reader.finish()
    scope()
    total = plan["counts"].get("windows",0)
    valid(reader.calls <= int(generate)*4 and (len(results)==total or
          generate and reader.calls==reader.maximum and len(results)<total), "missing_pair")
    # Partial passes are observations only. Reopen in order from cached answers.
    report = dict(common,plan=stamp,results=results,counts=dict(counts),unvisited=total-len(results))
    uid = key(report)
    store.put(uid,report)
    valid(store.get(uid)==report,"lost_readback")
    scope()
    print("review",uid,report["counts"],"unvisited",report["unvisited"],"new_calls",reader.calls)
    return uid


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("--plan")
    parser.add_argument("--generate",action="store_true")
    args = parser.parse_args()
    if args.generate and not args.plan:
        parser.error("register before generation")
    schedule.safe_dir(schedule.BROKER)
    with (schedule.BROKER/"book-session.lock").open("rb") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.generate:
                controls.permit()
        except (BlockingIOError,InterruptedError):
            raise SystemExit(42)
        preflight.main(args.generate)
        session.safe(lambda:session.protected("adjacent-arguments",args.generate,
                     lambda check,store:run(check,store,args.plan,generate=args.generate)))

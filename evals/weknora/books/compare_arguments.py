"""Freeze eligible chapter passages across the shelf. Trial one focus per numbered pilot.

One foreground invocation can request at most four local responses. A partial pair
remains in the original private store and never becomes a completed comparison.
"""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path

from books import shelf_session, term_census
from contexts.session import protected, safe
from d2_discourse_plan import BASE, MODEL, PILOT, desk, key, sha, valid
from d2_ordered_units import Reader
from d2_scholar_trial import limited


def pick(candidates,index,group):
    """Prefer theory with a distant caution. Neither printed-word overlap nor a result is used."""
    kinds = {r[3]:r[5] for r in index["rows"]}
    def rank(p):
        other = {kinds[r["id"]] for r in p.refs if r["id"] not in p.context}
        return (kinds[p.refs[p.anchor]["id"]] in {"方法","论点","解释","概念"},
                bool(other & {"异议","自我修正","限定","注释"}),len(set(p.packets)),
                sum(r["id"] not in p.context for r in p.refs),-p.run,-p.first-p.anchor)
    return max((w for w in candidates if w.group==group),key=rank,default=None)


def run(check,store,args):
    from catalog.services.research import chapter_arguments as ca, reading_register as rr
    from catalog.services.research import argument_steps as steps
    from d2_voice_cycle import resident
    from pressure_guard import mac_level
    from resource_cycle import inactive
    import book_review_desk as ui

    watch,budget = limited(store,check)
    items,select,current,context = term_census.environment(args.after,watch)
    register = desk.last(BASE/rr.STATUS)
    scope = {k:context[k] for k in ("source","knowledge","layout")}
    report = rr.available(register,scope,ui.artifact)
    valid(report and len(report["index"])==58,"update_register")
    policy = ui.artifact(scope["layout"])
    schedule = ui.artifact(args.opening)
    # An opening can finish between scheduling and comparison. Keep that opening,
    # never substitute the next chapter. The former plan conveys no read access.
    before,after = (ui.artifact(handle) for handle in (schedule["source"],args.after))
    valid(schedule["priority"]=="numbered" and not schedule["published"] and
          before["origin"]==after["origin"] and before["books"].keys()==after["books"].keys(),
          "changed_priority")
    targets = {row["book"]:row["group"] for row in schedule["order"]}
    valid(targets.keys()<=set(PILOT) and len(targets)==len(schedule["order"]),"different_pilots")
    program = [sha(Path(m.__file__)) for m in (ca,ca.reading_passages,ca.rv,term_census)]+[sha(Path(__file__))]
    if args.staged:
        program.insert(-1,sha(Path(steps.__file__)))
    frozen = ui.artifact(args.plan) if args.plan else None
    def guard():
        current()
        valid(desk.last(BASE/rr.STATUS)==register,"moved_register")

    def load(n):
        item = items[n-1]
        ed = item["edition"]
        entry = report["index"][ed]
        index = ui.artifact(entry["register"])
        part = ui.artifact(entry["part"])
        packets = []
        edition,_ = select(n,{item["work"]},packets=packets)
        valid(part["edition"]==ed and ui.artifact(part["queue"])["model"]==MODEL,"different_volume")
        passages = list(ca.windows(edition.view,part,index,packets,policy["contexts"],watch))
        guard()
        return edition.view,part,index,packets,passages

    # Only a previously sealed, truncated pair may use the larger output allowance.
    # Recreate both labels at the same budget. Never mix the short and long responses.
    old,prior,retry = None,None,{}
    if args.recover:
        old = ui.artifact(args.recover)
        prior = ui.artifact(old["plan"])
        valid(key(old)==args.recover and key(prior)==old["plan"] and old["version"]==ca.VERSION
              and old["scope"]==scope and old["register"]==register["checkpoint"]
              and old["model"]==MODEL and old["publication"] is False and old["academic_acceptance"] is None
              and not prior.get("recover"),"different_trial")
        for number,hold in old["holds"].items():
            if len(hold)==2 and hold[1]=="incomplete":
                handle = hold[0]
                valid(handle in prior["requests"][number][1:] and store.get(handle) is None and
                      store.get(key(["argument-incomplete",handle]))==dict(input=handle,status="incomplete"),
                      "missing_incomplete")
                retry[number] = handle
        valid(retry,"no_truncation")
    summary,requests,short = {},{},{}
    for n,item in enumerate(items,1):
        guard()
        ed = item["edition"]
        point = report["index"][ed]
        if not report["books"][ed].get("已二读"):
            valid(not ui.artifact(point["part"])["summary"]["counts"]["second"],"missed_edition")
            summary[str(n)] = [0,0,0]
            continue
        view,part,index,packets,windows = load(n)
        subset = [p for p in windows if p.group==targets.get(n)]
        summary[str(n)] = [len(windows),len(subset),len({u for p in windows for u in p.drafts})]
        if n in targets:
            former = ui.artifact(before["books"][ed])
            valid(former["entry"]["snapshot"]==part["entry"]["snapshot"] and
                  targets[n] in {g["id"] for g in part["summary"]["groups"]} and
                  targets[n] in {g["id"] for g in former["summary"]["groups"]} and
                  {tuple(b) for b in former["entry"]["bindings"]}<=
                  {tuple(b) for b in part["entry"]["bindings"]},"replaced_chapter")
            win = pick(subset,index,targets[n])
            if win:
                short[str(n)] = [win.key(),*[ca.request(view.book,win,MODEL,v)[0] for v in range(2)]]
                requests[str(n)] = short[str(n)] if str(n) not in retry else [
                    win.key(),*[ca.request(view.book,win,MODEL,v,limit=1200)[0] for v in range(2)]]
                if args.staged:
                    requests[str(n)] = [win.key(),*[steps.screen(view.book,win,MODEL,v)[0] for v in range(2)]]
        del view,windows,packets,part,index
    plan = dict(register=register["checkpoint"],scope=scope,opening=args.opening,model=MODEL,program=program,
                summary=summary,requests=requests,publication=False,academic_acceptance=None)
    if args.staged:
        plan.update(staged=steps.VERSION)
        if args.control:
            control = ui.artifact(args.control)
            ref = ui.artifact(control["plan"])
            valid(key(control)==args.control and key(ref)==control["plan"] and
                  control["version"]==ca.VERSION and control["publication"] is False
                  and control["academic_acceptance"] is None and
                  all(plan[k]==ref[k] for k in ("register","scope","opening","model","summary"))
                  and all(plan[k]==control[k] for k in ("register","scope","model"))
                  and {k:r[0] for k,r in ref["requests"].items()}=={k:r[0] for k,r in requests.items()},
                  "different_comparison")
            plan["control"] = args.control
    if retry:
        valid(dict(prior,program=program)==dict(plan,requests=short) and
              prior["program"][1:-1]==program[1:-1],"changed_material")
        plan.update(recover=args.recover,retry=retry)
    guard()
    if not args.plan:
        valid(not args.generate and not args.record,"freeze_first")
        store.put(key(plan),plan)
        valid(ui.artifact(key(plan))==plan,"unreadable_plan")
        print("plan",key(plan),len(summary),sum(bool(a) for a,b,c in summary.values()),
              sum(a for a,b,c in summary.values()),sum(c for a,b,c in summary.values()),
              {n:summary[str(n)] for n in PILOT},list(requests),flush=True)
        return
    valid(plan==frozen and args.plan==key(plan) and requests,"changed_plan")
    if args.generate and (mac_level()!=1 or not inactive() or resident(watch) or mac_level()!=1):
        raise InterruptedError("not_idle")
    reader = Reader(watch,store,int(args.generate))
    local = shelf_session.BatchBudget(budget,mac_level)
    reader.chapter_budget = local
    totals,books,holds = Counter(),{},{}
    try:
        for n in PILOT:
            if str(n) not in requests:
                continue
            guard()
            expected = requests[str(n)]
            view,part,index,packets,windows = load(n)
            w, = [p for p in windows if p.key()==expected[0]]
            ed = view.book.source["edition"]
            limit = 1200 if str(n) in retry else 720
            def ask(req):
                handle,prompt,data,schema,cap = req
                guard()
                stop = key(["argument-incomplete",handle])
                if store.get(stop):
                    valid(store.get(stop)==dict(input=handle,status="incomplete") and store.get(handle) is None,
                          "changed_stop")
                    holds[str(n)] = [handle,"incomplete"]
                    return None
                cached = store.get(handle)
                if cached is None:
                    if reader.calls>=reader.maximum:
                        print("pending",n,v,reader.calls,flush=True)
                        return None
                    local.before_request(reader.calls)
                try:
                    answer = reader.ask("source-argument",handle,prompt,data,schema,guard,cap)
                except ValueError as e:
                    if str(e)!="incomplete generation":
                        raise
                    guard()
                    store.put(stop,dict(input=handle,status="incomplete"))
                    local.after_receipt(reader.calls)
                    holds[str(n)] = [handle,"incomplete"]
                    return None
                if cached is None:
                    local.after_receipt(reader.calls)
                valid(answer and ui.artifact(handle,key(answer))==answer,"lost_answer")
                return answer

            answers = []
            for v in range(2):
                req = (steps.screen(view.book,w,MODEL,v) if args.staged else
                       ca.request(view.book,w,MODEL,v,limit=limit))
                valid(req[0]==expected[1+v],"changed_request")
                answer = ask(req)
                if answer is None:
                    if str(n) in holds:
                        break
                    return
                try:
                    if args.staged:
                        chain = [answer]
                        for sub in steps.reasons(view.book,w,MODEL,v,answer):
                            detail = ask(sub)
                            if detail is None:
                                if str(n) in holds:
                                    break
                                return
                            chain.append(detail)
                        if str(n) in holds:
                            break
                        answer = chain
                    ca.bind(view.book,w,MODEL,v,answer,limit=limit)
                except ValueError as error:
                    if str(error) not in ("bad_argument","wrong_field","unexpected_fields","wrong_links",
                                         "ungrounded_relation"):
                        raise
                    holds[str(n)] = [req[0],str(error),key(answer)]
                    break
                answers.append(answer)
            if len(answers)<2:
                valid(str(n) in holds,"missing_hold")
                continue
            entry = ca.summary(view.book,w,MODEL,answers,limit=limit)
            if retry and str(n) not in retry:
                valid([entry]==old["books"][ed],"changed_completed_pair")
            books[ed] = [entry]
            notes,votes = ca.project(view.book,w,MODEL,answers,limit=limit)
            graph = notes.graph
            stats = Counter(windows=1,sentences=len(w.refs),links=len(votes),proposals=sum(map(len,votes.values())))
            if args.staged:
                for chain,rows in zip(entry["steps"],entry["decisions"],strict=True):
                    valid(len(rows)==len(w.refs)-1,"lost_rows")
                    stats.update(decisions=len(rows),calls=len(chain),explanations=len(chain)-1)
                    for i,role,second,state in rows:
                        stats.update(expanded=int(second is not None),disputed=int(state=="作用有分歧"),
                                     missing_text=int(state=="表述不全"),open=int(role=="待核"),
                                     background=int(role=="只作背景"),unlinked=int(role=="无直接联系"))
                    for h,s in chain:
                        valid(ca.project(view.book,w,MODEL,answers,withdrawn={s}) is None,
                              "withdrawn_response")
                valid(stats["expanded"]==stats["proposals"]+stats["disputed"]+stats["missing_text"] and
                      stats["decisions"]==stats["expanded"]+stats["open"]+stats["background"]+stats["unlinked"],
                      "lost_decision")
            for link in entry["links"]:
                repeated = len(link["links"])==2
                stats.update(repeated=int(repeated),outside=int(link["outside"]),
                             repeated_outside=int(link["outside"] and repeated),
                             other=int(link["other"]),no_shared_form=int(not link["shared"]),
                             repeated_no_shared=int(repeated and not link["shared"]))
                for uid in link["links"]:
                    edge = graph.nodes[uid]
                    check()
                    md = notes.markdown([*edge["parents"],uid])
                    valid(md.count(" → ")>=2 and notes.notes[uid] in md and
                          all(uid in graph.affected([p["id"]]) for p in w.refs),"broken_argument")
                    changed,_ = ca.project(view.book,w,MODEL,answers,limit=limit,withdrawn={uid})
                    valid(uid not in changed.graph.nodes and set(edge["parents"])<=changed.graph.nodes.keys()
                          and notes.notes[uid] not in changed.graph.nodes,"bad_retraction")
                    stats["retracted"] += 1
            for ref in w.refs:
                watch()
                changed,missing = ca.project(view.book,w,MODEL,answers,limit=limit,withdrawn={ref["id"]})
                valid(not missing and not changed.graph.nodes,"stale_context")
            repeat,_ = ca.project(view.book,w,MODEL,answers,limit=limit,withdrawn={"unrelated"})
            valid(repeat.dependency_map()==notes.dependency_map(),"unrelated_loss")
            totals.update(stats)
            print("pilot",n,w.run,w.first,w.anchor,dict(stats),flush=True)
            del view,part,index,packets,windows
    finally:
        reader.finish()
    guard()
    valid(len(books)+len(holds)==len(requests) and program[-1]==sha(Path(__file__)),"incomplete_audit")
    result = dict(version=steps.VERSION if args.staged else ca.VERSION,plan=args.plan,scope=scope,
                  register=plan["register"],model=MODEL,
                  books=books,holds=holds,counts=dict(totals),publication=False,academic_acceptance=None)
    stamp = key(result)
    store.put(stamp,result)
    state = dict(state=result["version"],checkpoint=stamp,scope=scope,register=plan["register"])
    valid(ca.available(state,scope,plan["register"],ui.artifact)==result,"lost_comparison")
    if args.record:
        valid(not reader.calls and not args.generate and books,"requires_replay")
        if args.control:
            valid(desk.last(BASE/ca.STATUS)["checkpoint"] in (args.control,stamp)
                  and control["books"].keys()<=books.keys(),"changed_control")
        guard()
        if not state.items()<=desk.last(BASE/ca.STATUS).items():
            desk.append(BASE,ca.STATUS,state)
        guard()
        valid(state.items()<=desk.last(BASE/ca.STATUS).items(),"lost_status")
    print("compared",stamp,dict(totals),list(holds),reader.calls,args.record,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--opening",required=True)
    cli.add_argument("--plan")
    protocol = cli.add_mutually_exclusive_group()
    protocol.add_argument("--recover",help="First report with a truncated pair. Freeze the recovery before running.")
    protocol.add_argument("--staged",action="store_true",help="Classify all sentences, then explain from the original.")
    cli.add_argument("--control",help="Require the same frozen comparison windows as an earlier single-step run.")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--generate",action="store_true")
    mode.add_argument("--record",action="store_true")
    args = cli.parse_args()
    if args.control and not args.staged:
        cli.error("--control requires --staged")
    safe(lambda:protected("source-arguments",args.generate,lambda check,store:run(check,store,args)))

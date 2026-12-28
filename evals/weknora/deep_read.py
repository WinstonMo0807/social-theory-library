"""Single writer, private D2 trial. Uses the existing read-only Mac environment."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import time
import traceback
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
import compilation_status as desk

from pressure_guard import TrialGuard

ROOT = Path.home()/".local/share/stl/weknora-standard"
BASE = ROOT/"d2-20261225"
SHELF = ROOT/"research-tasks-20261224/shelf.json"
SHA = "8af1d89b86e49179c63fc2fc8f78a3be7e9d469ba54f090837cfebbad05c9b72"


def run(args, guard):
    from readonly import g
    import research_tasks as rt
    from theory_jobs import Archive
    from catalog.services.semantic_search import viewer_access_statuses
    from catalog.services.academic_reading import authorized_volume, digest, ensure, PLAN

    raw = SHELF.read_bytes()
    ensure(sha256(raw).hexdigest()==SHA, "shelf_changed")
    shelf = json.loads(raw)
    items = shelf["items"]
    statuses = viewer_access_statuses(authenticated=True)
    ensure(len(items)==58 and str(g.pk)==shelf["generation"], "stale_generation")

    def check():
        guard()
        if desk.request(BASE)!="release":
            raise InterruptedError("operator")

    def scope():
        check()
        rt.check_scope(g,statuses,items)

    scope()
    started = time.monotonic()
    totals, keys = Counter(), []
    with Archive(BASE/"artifacts") as store:
        if args.mode in ("mentions","links","notebook"):
            from catalog.services.academic_links import MentionIndex, vocabulary
            works={x["work"] for i,x in enumerate(items,1) if not args.edition or i in args.edition}
            vocab=vocabulary(works)
            index=MentionIndex(vocab)
            seen={}
            pages=[]
        for i, item in enumerate(items,1):
            if args.edition and i not in args.edition:
                continue
            check()
            book = authorized_volume(item, statuses, check)
            key = digest([PLAN, SHA, book.snapshot, args.width])
            plan = store.step("plan", key, lambda:book.plan(check,args.width), scope)
            ensure(plan["snapshot"]==book.snapshot and plan["source"]==book.source, "scope_changed")
            # Check the saved plan against live pages even on resume.
            expected = book.windows(args.width)
            cross = 0
            for j,(part,(group, spans)) in enumerate(zip(plan["parts"],expected,strict=True)):
                if j%128 == 0:
                    check()
                proof = book.evidence(spans)
                ensure(part==dict(group=group,ranges=[list(s) for s in spans],proof=proof["id"]), "range_drift")
                book.verify(proof)
                cross += len(spans)>1
            result = dict(books=1, pages=len(book.pages), blank=len(plan["blank"]),
                          characters=plan["characters"], windows=len(plan["parts"]),
                          multi_page=cross, headings=len(plan["headings"]),
                          unstructured=int(not plan["headings"]))
            if args.mode=="packets":
                from deep_jobs import stage_book, VERSION, PROMPT
                key=digest(["input-audit-1",digest(plan),VERSION,PROMPT])
                staged=store.step("packets",key,lambda:stage_book(book,plan,check),scope)
                rows=staged["queue"]
                ensure(staged["snapshot"]==book.snapshot and staged["plan"]==digest(plan)
                       and len(rows)==len(plan["parts"]) and all(r["proof"]==part["proof"]
                       for r,part in zip(rows,plan["parts"])),"bad_packets")
                result.update(sentences=sum(r["sentences"] for r in rows),
                              empty_prompts=sum(r["sentences"]==0 for r in rows),
                              many_sentences=sum(r["sentences"]>64 for r in rows),
                              prepared=len(rows))
            if args.mode=="leaves":
                from catalog.services.academic_reading import leaf_coverage, leaf_states
                key=digest(["leaves-1",digest(plan)])
                leaves=store.step("leaves",key,lambda:leaf_coverage(book,plan,check),scope)
                statuses_by_leaf=Counter(state for _,state in leaf_states(leaves,plan,{}))
                result.update(leaves=len(leaves["by_order"]),pending=statuses_by_leaf["尚未处理"],
                              anomalies=statuses_by_leaf["原文异常"],
                              across_windows=sum(len(ids)>1 for _,ids in leaves["by_order"]))
            if args.mode in ("mentions","links","notebook"):
                key=digest([book.snapshot,index.fingerprint])
                postings=store.step("mentions",key,lambda:index.scan(book,check),scope)
                count=0
                for entry,ref in index.resolved(book,postings,check):
                    count+=1
                    seen.setdefault((entry["kind"],entry["target"]),set()).add(item["work"])
                result.update(mentions=count,forms_per_book=len(postings["hits"]))
                if args.mode=="notebook":
                    from catalog.services.academic_notebook import Notebook
                    from catalog.services.academic_wiki import evidence_index
                    blocks,proofs=evidence_index(book,index.resolved(book,postings,check))
                    def build(held=()):
                        return Notebook([],{item["edition"]:book},mentions=(blocks,proofs),withdrawn=held)
                    notebook=build()
                    deps=notebook.dependency_map()
                    ensure(len(deps)==2*count and not notebook.graph.collection(kind="reading_lead"),"bad_notes")
                    if proofs:
                        rid=next(iter(proofs))
                        affected=notebook.graph.affected([rid])
                        remaining=build([rid]).dependency_map()
                        ensure(remaining=={k:v for k,v in deps.items() if k not in affected} and
                               deps==build().dependency_map(),"notebook_rollback")
                        result.update(withdrawal=1,affected=len(affected))
                    result.update(notes=len(notebook.notes))
                    key=digest([book.snapshot,index.fingerprint,deps])
                    scope()
                    store.put(key,dict(snapshot=book.snapshot,lexicon=index.fingerprint,dependencies=deps))
                if args.mode=="links":
                    from catalog.services.academic_wiki import verify_withdrawal
                    page,trial=verify_withdrawal(book,index.resolved(book,postings,check))
                    key=digest(page)
                    scope()
                    store.put(key,page)
                    pages.append(page)
                    result.update(links=sum(len(e["locations"]) for e in page["entries"]),
                                  withdrawal_trials=int(trial))
            if args.mode in ("read","synthesis"):
                from deep_jobs import start_model, read_batch, synthesize_batch
                selected=None
                if args.chapter is not None:
                    ensure(1<=args.chapter<=len(plan["headings"]), "chapter_unavailable")
                    selected=plan["headings"][args.chapter-1]["id"]
                scope()
                model=start_model(check,store,BASE)
                try:
                    if args.mode=="synthesis":
                        result=synthesize_batch(book,plan,model,store,scope,limit=args.limit)
                    else:
                        result=read_batch(book,plan,model,store,scope,limit=args.limit,group=selected)
                    result.update(model.usage)
                    desk.record(BASE,args.mode,"finished_batch",result)
                    print(json.dumps(result))
                finally:
                    model.http.close()
                return
            if args.mode=="audit":
                # Blind to content: derive a test string that crosses two adjacent PDF pages.
                for a,b in zip(book.pages,book.pages[1:]):
                    if len(a.text.strip())>=14 and len(b.text.strip())>=14:
                        raw = a.text[-14:]+b.text[:14]
                        matches = list(book.literal(raw,check))
                        wanted = book.evidence([(a.number,len(a.text)-14,len(a.text)),(b.number,0,14)])
                        ensure(wanted in matches, "boundary_not_found")
                        result["boundary_probes"]=1
                        break
            scope()
            totals.update(result)
            keys.append(key)
            if i%5==0 or args.edition:
                print("checked",i,dict(totals),flush=True)
            time.sleep(.1)
        scope()
        ensure(len(keys)==len(args.edition or items), "edition_count")
        report = dict(mode=args.mode, scope=SHA, plan=PLAN, width=args.width, keys=keys,
                      totals=dict(totals), stage="source_only")
        if args.mode in ("mentions","links","notebook"):
            ensure(vocab==vocabulary(works),"lexicon_changed")
            report.update(lexicon=index.fingerprint,stage="lexical_candidates")
            totals.update(vocabulary=len(vocab["entries"]), matched_objects=len(seen),
                          shared_spellings=sum(len(v)>1 for v in seen.values()),
                          other_titles=sum(len(v-{target}) for (kind,target),v in seen.items() if kind=="work"))
            report["totals"]=dict(totals)
        if args.mode=="notebook":
            report.update(stage="unlinked_notes")
        if args.mode=="links":
            from catalog.services.academic_wiki import cross_work_links
            allowed={v["edition"]:v for i,v in enumerate(items,1) if not args.edition or i in args.edition}
            reverse=cross_work_links(pages,allowed)
            linked=sum(len(row["blocks"]) for hit in reverse for row in hit["sources"])
            ensure(linked==totals["links"]==totals["mentions"],"missing_backlink")
            scope()
            store.put(digest(reverse),reverse)
            report.update(backlinks=digest(reverse),stage="index_only")
        store.put(digest(report), report)
        desk.record(BASE,args.mode,"snapshot",totals)
        print(json.dumps(dict(**totals, seconds=round(time.monotonic()-started,2),
                              receipt=digest(report),stage=report["stage"])),flush=True)


if __name__=="__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=["audit","packets","plan","read","mentions","leaves","links","notebook","synthesis"])
    cli.add_argument("--width",type=int,default=780,choices=range(128,1025),metavar="128..1024")
    cli.add_argument("--edition", nargs="+",type=int,choices=range(1,59),metavar="1..58")
    cli.add_argument("--limit",type=int,choices=range(1,17),default=1)
    cli.add_argument("--chapter",type=int)
    args=cli.parse_args()
    if args.mode in ("read","synthesis") and len(args.edition or [])!=1:
        cli.error("read requires one --edition")
    if args.chapter is not None and args.mode!="read":
        cli.error("--chapter requires read")
    os.umask(0o077)
    BASE.mkdir(mode=0o700, exist_ok=True)
    if BASE.is_symlink() or BASE.stat().st_uid!=os.getuid() or BASE.stat().st_mode & 0o077:
        raise SystemExit("private directory required")
    try:
        with TrialGuard(BASE,"d2-"+args.mode) as monitor:
            run(args,monitor.check)
    except Exception as exc:
        state="deferred" if str(exc)=="idle_required" else "paused" if isinstance(exc,InterruptedError) else "failed"
        desk.record(BASE,args.mode,state,{})
        print(type(exc).__name__, [(Path(t.filename).name,t.lineno) for t in
                                  traceback.extract_tb(exc.__traceback__)[-6:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

"""Plan the authorized shelf from its own ledger. One invocation may advance one root only."""
from argparse import ArgumentParser, Namespace
from collections import Counter
from fractions import Fraction
from pathlib import Path

from contexts.session import protected,safe
from d2_discourse_plan import BASE,PILOT,desk,key,sha,valid


def inventory(parts, totals, resume=None):
    """Prefer the least covered edition, then in-progress groups in original order.

    Group continuity affects priority only, never the eligibility of unplaced text.
    """
    counts = Counter()
    rows, order, reasons = [], [], Counter()
    for n,part in enumerate(parts,1):
        valid(n == part["ordinal"], "wrong_order")
        summary = part["summary"]
        sums = Counter()
        roots = set()
        todo = []
        chapter = False
        for pos,g in enumerate(summary["groups"]):
            root,c = g["root"],g["counts"]
            valid(type(root) is int and root>=0 and root not in roots,"invalid_root")
            roots.add(root)
            required = ("lines","first","second","need_first","need_second")
            valid(all(type(c[k]) is int and c[k]>=0 for k in required) and
                  c["lines"]==c["first"]+c["need_first"] and c["first"]==c["second"]+c["need_second"],
                  "invalid_coverage")
            stage = ("first" if c["need_first"] else "second" if c["need_second"]
                     else "review" if c["lines"] else "no_text")
            valid(g["stage"]==stage, "misstated_stage")
            sums.update(c)
            counts.update(groups=1)
            counts["stage_"+stage]+=1
            structural = sorted(set(g["issues"])-{"unread_section"})
            continuous = not structural and g["kind"]=="chapter"
            chapter |= continuous and bool(c["lines"])
            reasons.update(structural)
            row = dict(book=n,root=root,group=g["id"],stage=stage,kind=g["kind"],issues=structural,
                       lines=c["lines"],first=c["first"],second=c["second"],
                       need_first=c["need_first"],need_second=c["need_second"])
            rows.append(row)
            if stage in ("review","no_text"):
                continue
            started = c["second"]>0 or 0<c["first"]<c["lines"]
            todo.append(((not started, not continuous, stage!="second", pos),row))
        for k in ("lines","first","second","need_first","need_second"):
            valid(sums[k]==summary["counts"][k],"book_total")
            counts[k]+=sums[k]
        counts.update(books=1,not_started=int(not sums["first"]),with_second=int(bool(sums["second"])),
                      without_chapter=int(not chapter),open_books=int(bool(todo)))
        if todo:
            # Fractions handle ties exactly. A tiny group is never a proxy for a whole book.
            priority = (Fraction(sums["first"]+sums["second"],2*sums["lines"]),n not in PILOT,n)
            order.append((priority,min(todo,key=lambda x:x[0])[1]))
    valid(all(counts[k]==totals[k] for k in ("lines","first","second","need_first","need_second","groups")),
          "shelf_total")
    scheduled = [row for _,row in sorted(order,key=lambda x:x[0])]
    if resume:
        found = [row for row in rows if (row["book"],row["root"])==resume]
        valid(len(found)==1 and found[0]["stage"] in ("first","second"), "not_open")
        scheduled = found+[r for r in scheduled if r["book"]!=resume[0]]
    return dict(groups=rows,order=scheduled,counts=dict(counts),issues=dict(reasons))


def prepare(check,store,args):
    """Reopen the complete inventory before returning a process-local permission check."""
    from books import layout_impact
    from d2_ordered_wiki import sources
    import ordered_desk as ui
    from catalog.services.research import book_compilation as bc, book_review, scan_dependencies, scan_queue
    items,access,_,stages,preview,edits,_,fresh = sources(check)
    head,receipt = ui.compilation(ui.latest())
    knowledge = desk.last(BASE/book_review.STATUS)
    layout = desk.last(BASE/scan_dependencies.STATUS)
    origin = receipt["origin"]
    valid(len(items)==58 and origin["preview"]==preview and origin["edits"]==key(edits)
          and head["checkpoint"]==args.after==key(receipt) and origin["code"]==bc.signature()
          and receipt["books"].keys()=={item["edition"] for item in items}, "changed_inventory")
    book_review.active(head,knowledge,ui.artifact(knowledge["checkpoint"]))
    verified = ui.artifact(layout["checkpoint"])
    valid(layout["state"]=="private_layout_trial" and verified["source"]==layout["source"]==args.after
          and verified["knowledge"]==layout["knowledge"]==knowledge["checkpoint"]
          and verified["code"]==layout_impact.programs() and verified["index"]==scan_queue.INDEX
          and verified["version"]==scan_dependencies.VERSION and verified["publication"] is False
          and verified["academic_review"] is None, "reconcile_before_scheduling")

    def current():
        check()
        fresh()
        valid(head==desk.last(BASE/bc.STATUS) and desk.last(BASE/book_review.STATUS)==knowledge
              and layout==desk.last(BASE/scan_dependencies.STATUS)
              and desk.last(BASE/"ordered.status.jsonl")==stages[-1][1],"moved")

    def parts():
        for item in items:
            check()
            ed = item["edition"]
            part = ui.artifact(receipt["books"][ed])
            idx = stages[-1][3]["index"][ed]
            valid(part["edition"]==ed and part["ordinal"]==idx["ordinal"] and part["queue"]==idx["queue"]
                  and part["entry"]["snapshot"]==idx["snapshot"] and part["legacy"]==idx["legacy"],"wrong_book")
            yield part

    resume = None
    if args.resume:
        old = ui.artifact(args.resume)
        valid(old["version"]=="scan-continuation-1" and old["chapter"]==args.after
              and old["knowledge"]==knowledge["checkpoint"] and old["layout"]==layout["checkpoint"]
              and old["published"] is False,"stale_continuation")
        resume = (old["book"],old["root"])
    current()
    result = inventory(parts(),receipt["counts"],resume)
    report = dict(result,source=args.after,knowledge=knowledge["checkpoint"],layout=layout["checkpoint"],
                  program=sha(Path(__file__)),resume=args.resume,published=False,academic_acceptance=None)
    stamp = key(report)
    store.put(stamp,report)
    valid(ui.artifact(stamp)==report, "missing_plan")
    current()
    return report,items,access,receipt,current


def run(check,store,args):
    from books import layout_continue
    result,_,_,_,current = prepare(check,store,args)
    print("plan",key(result),result["counts"],result["issues"],flush=True)
    if not result["order"]:
        valid(not result["counts"]["need_first"] and not result["counts"]["need_second"],"lost_scope")
        print("no open text, review and structural checks separate",flush=True)
        return
    selected=result["order"][0]
    print("selected",{k:v for k,v in selected.items() if k!="group"},flush=True)
    if args.batch:
        current()
        layout_continue.run(check,store,Namespace(after=args.after,book=selected["book"],
                            root=selected["root"],batch=True))


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--resume",help="Receipt of the specific unfinished chapter to continue")
    cli.add_argument("--batch",action="store_true")
    args = cli.parse_args()
    safe(lambda:protected("shelf-step",args.batch,lambda check,store:run(check,store,args)))

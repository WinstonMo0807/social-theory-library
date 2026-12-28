"""One serial chapter step and its local layout/knowledge reconciliation, no online delivery."""
from argparse import ArgumentParser, Namespace
from pathlib import Path

from books import continue_chapter, layout_impact
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid


def coordinate(after, requested, state, chapter, project):
    start = state()
    valid(start[0] == after, "stale_chapter")
    # A missing projection or recovered model reply consumes the entire invocation.
    chapter(bool(requested and start[2]))
    updated = state()
    if not updated[2]:
        project()
    final = state()
    valid(final[:2] == updated[:2] and final[2], "projection_incomplete")
    return final


def run(check, store, args):
    from catalog.services.research import book_compilation, book_knowledge, scan_queue, scan_dependencies
    import ordered_desk as ui
    code = layout_impact.programs()

    def state():
        check()
        chapter = desk.last(BASE/book_compilation.STATUS)["checkpoint"]
        target = desk.last(BASE/book_knowledge.STATUS).get("checkpoint")
        last = desk.last(BASE/scan_dependencies.STATUS)
        if not target or (last.get("source"), last.get("knowledge")) != (chapter, target):
            return chapter, target, None
        valid(last["state"] == "private_layout_trial", "status")
        summary = ui.artifact(last["checkpoint"])
        valid((summary["source"], summary["knowledge"]) == (chapter, target)
              and summary["publication"] is False and summary["academic_review"] is None
              and ui.artifact(target)["source"] == chapter, "unbound_checkpoint")
        current = (summary["index"] == scan_queue.INDEX and summary["version"] == scan_dependencies.VERSION
                   and summary["code"] == code)
        return chapter, target, last["checkpoint"] if current else None

    def step(generate):
        return continue_chapter.run(check, store, Namespace(**dict(vars(args), batch=generate)),
                                     refresh=lambda:layout_impact.run(check, store, reconcile=True))

    result = coordinate(args.after, args.batch, state, step, lambda:layout_impact.run(check, store))
    layout = ui.artifact(result[2])
    check()
    valid(result == state(), "moved")
    obj = dict(version="scan-continuation-1", before=args.after, book=args.book, root=args.root,
               chapter=result[0], knowledge=result[1], layout=result[2], code=sha(Path(__file__)),
               pending=len(layout["holds"]), context_only=layout["counts"]["context_only"],
               published=False)
    stamp = key(obj)
    store.put(stamp, obj)
    valid(store.get(stamp) == obj, "receipt")
    print(stamp, obj, flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--after", required=True)
    parser.add_argument("--book", type=int, choices=range(1,59), required=True)
    parser.add_argument("--root", type=int, required=True)
    parser.add_argument("--batch", action="store_true")
    args = parser.parse_args()
    safe(lambda:protected("layout-continuation", args.batch, lambda check, store:run(check, store, args)))

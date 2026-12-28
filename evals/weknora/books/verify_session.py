"""Independent serial control using the old single-edition compiler with no extra calls."""
from argparse import ArgumentParser, Namespace
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from books import compile_book, layout_impact, shelf_session
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid


class Control:
    """Only intermediate *content-addressed* receipts may be written, to memory alone."""
    def __init__(self, store, status, old):
        self.underlying, self.status = store, status
        self.data = {}
        self.head = dict(checkpoint=key(old),counts=old["counts"],state=old["state"])

    def last(self, path):
        return self.head if path==BASE/self.status else desk.last(path)

    def get(self, handle):
        if handle in self.data:
            return self.data[handle]
        return self.underlying.get(handle)

    def put(self, handle, body):
        valid(key(body)==handle and self.get(handle) in (None,body),"non_deterministic")
        self.data[handle] = body

    def event(self, name, *args, **attrs):
        if name=="chapter-budget":
            self.underlying.event(name,*args,**attrs)

    def append(self, base, status, head):
        valid((base,status)==(BASE,self.status) and head["state"]=="private_compilation"
              and head["checkpoint"] in self.data
              and self.data[head["checkpoint"]]["counts"]==head["counts"], "unexpected_append")
        self.head = head


def run(check,store,identifier):
    import ordered_desk as ui
    from catalog.services.research import book_compilation as bc, book_review, scan_dependencies
    start = monotonic()
    fetch = compile_book.fetcher(store)
    done = fetch(identifier)
    intent = fetch(done["session"])
    plan = fetch(intent["plan"])
    old = fetch(plan["source"])
    valid(intent["version"]=="shelf-session-2" and intent["publication"] is False
          and intent["program"]==shelf_session.programs()
          and done["academic_acceptance"] is None and done["publication"] is False,"different_session")
    source,receipt = ui.compilation(ui.latest())
    knowledge = desk.last(BASE/book_review.STATUS)
    layout = desk.last(BASE/scan_dependencies.STATUS)
    valid(receipt["origin"]==old["origin"] and source["checkpoint"]==done["source"]
          and knowledge["checkpoint"]==done["knowledge"]==layout["knowledge"]
          and layout["checkpoint"]==done["layout"] and layout["source"]==done["source"]
          and fetch(done["layout"])["code"]==layout_impact.programs(), "wrong_scope")
    book_review.active(source,knowledge,fetch(done["knowledge"]))

    def stable():
        check()
        valid(source==desk.last(BASE/bc.STATUS) and knowledge==desk.last(BASE/book_review.STATUS)
              and layout==desk.last(BASE/scan_dependencies.STATUS),"moved")

    selected = plan["order"][:intent["books"]]
    valid(0<len(selected)==intent["books"] and
          len({r["book"] for r in selected})==len(selected),"wrong_order")
    # Run in reverse order too, so the aggregate can never depend on which book came first.
    control = Control(store,bc.STATUS,old)
    for row in reversed(selected):
        stable()
        args = Namespace(book=row["book"],root=row["root"],after=control.head["checkpoint"],batches=0)
        with patch.object(compile_book,"desk",control):
            compile_book.run(stable,control,args)
        stable()
    valid(control.head["checkpoint"]==done["source"] and control.get(done["source"])==receipt,
          "serial_disagreement")
    delta = {k:receipt["counts"].get(k,0)-old["counts"].get(k,0)
             for k in ("first","second","drafts","holds","notes")}
    stable()
    row = dict(completion=identifier,source=done["source"],books=len(selected),
               control_calls=0,delta=delta,program=sha(Path(__file__)),
               elapsed_ms=round((monotonic()-start)*1000),publication=False,academic_acceptance=None)
    stamp = key(row)
    store.put(stamp,row)
    valid(fetch(stamp)==row,"lost_control")
    print("matched serial",stamp,row,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--receipt",required=True)
    args = cli.parse_args()
    safe(lambda:protected("shelf-serial-check",False,lambda check,store:run(check,store,args.receipt)))

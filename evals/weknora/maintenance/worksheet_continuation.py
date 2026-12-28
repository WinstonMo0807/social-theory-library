"""Continue an existing private native draft. No account, page creation, publication or service startup."""
import re

from books import annotated_native, verify_annotated_queue as trial
from corrections.restart import Journal
from d2_discourse_plan import BASE, desk, key, valid
from resource_cycle import inactive


class Tail(Journal):
    """One separate private directory under the original writer lock, never the baseline journal."""
    def exists(self):
        desk.verify_directory(self.home.parent)
        try:
            self.home.lstat()
        except FileNotFoundError:
            return False
        desk.verify_directory(self.home)
        return True

    def read(self, number, kind):
        return super().read(number, kind) if self.exists() else None

    def put(self, number, kind, receipt):
        if not self.exists():
            valid(kind == "intent", "missing_intent")
            self.home.mkdir(mode=0o700)
        super().put(number, kind, receipt)

    def keys(self):
        if not self.exists():
            return set()
        keys = set()
        for path in self.home.iterdir():
            match = re.fullmatch(r"v([1-9][0-9]*)-(intent|verified)\.json", path.name)
            valid(match is not None, "unexpected_journal_file")
            pair = (int(match[1]), match[2])
            valid(self.path(*pair) == path, "other_receipt")
            keys.add(pair)
        return keys


def destination(queue, group, history, client, current):
    """For a locked native batch only. The existing sender verifies the entire prefix before PUT."""
    from catalog.services.research.worksheet_continuation import Continuation, location
    from catalog.services.academic_reading import digest
    import d2_adopted_draft as adopted
    from d2_wiki_revision import MARK
    current()
    target = queue.prepared(group).page
    tail = Tail(location(BASE, target["spec"]["slug"]))
    log = Continuation(queue, group, history, tail)
    seal = digest(target)

    class Existing(adopted.Native):
        def apply(self, spec, content, n):
            valid(self.calls == 0 and type(n) is int and n == log.head["version"]
                  and spec == target["spec"] and content == target["draft"]["content"]
                  and spec["slug"] == self.slug and spec["status"] == "draft"
                  and log.open == log.proposal(), "outside_registered_page")
            self.private()
            current()
            valid(digest(self.kb) == history.pin.knowledge_base and
                  digest(queue.prepared(group).page) == seal, "changed_before_send")
            self.calls += 1
            r = self.c.session.put(self.page, headers=MARK, json=dict(version=n, status="draft", content=content))
            valid(r.status_code == 200, "revision_conflict")
            return r.json()

    native = Existing(client, target["spec"]["slug"])
    valid(digest(native.kb) == history.pin.knowledge_base, "different_kb")
    native.private()
    current()
    return log, native


def preview(check, store, after, proof, selection):
    """Compute the next withdrawal from real historical anchors, with NO intent/ack or native client."""
    from django.db import connection
    from catalog.services.research import annotated_queue as aq, book_knowledge as bk
    from catalog.services.research.worksheet_continuation import Continuation, successor
    import compiled_sources_desk as app, wiki_review_desk as old, wiki_increment_desk as later
    import d2_adopted_draft as adopted

    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0] == "on", "not_readonly")
    state = app.heads()
    valid(state[0]["checkpoint"] == after and inactive(), "different_edition")
    kb = adopted.target()
    registered = app.artifact(selection)
    valid(registered["after"] == after and registered["proofs"] == [old.PROOF, proof] and
          registered["publication"] is False, "unregistered")
    g, admin, items, access, guide, fresh, identity, catalogue, _, graph = trial.current_routes.prepare(
        check, store, after, with_graph=True)

    def current():
        fresh()
        valid(app.heads() == state and desk.last(BASE/later.STATUS)["checkpoint"] == proof
              and kb == adopted.target(), "changed_branch")

    current()
    bindings = trial.sheets(admin, items, access, app.artifact(after), proof, check, current)
    original = graph.task
    active = set(original.readings.pages)
    cases = [trial.select(v, rows, graph, active, check)[0] for v, rows in bindings]
    public = {tuple(i[k] for k in ("edition","asset","rev")) for i in items if i["access"] == "public"}
    before = original.sync()
    held = before[1] | {k for c in cases for k in c.dependencies}
    memory = bk.BookKnowledge(original.readings.index.guide, graph.links, list(original.pages.values()),
                              public, lambda:(key(sorted(held)), held), check)
    verified = set(original.readings.available(check).positions)
    snapshot = trial.knowledge.check_links(memory, verified, check)
    valid(snapshot["units"].keys() == active - {u for c in cases for u in c.affected}, "incorrect_holds")

    chains = [annotated_native.history(v, kb, pointer, pointer == old.PROOF, check)
              for (v, _), pointer in zip(bindings, (old.PROOF, proof), strict=True)]
    valid([vars(h.pin) for h in chains] == registered["targets"], "changed_history")
    queue = aq.AnnotatedQueue(memory.task, [(v,h.pin) for (v,_),h in zip(bindings,chains,strict=True)], current)

    class Empty:
        def keys(self):
            return set()

    totals = []
    for (view, _), h in zip(bindings, chains, strict=True):
        group = view.original.page["spec"]["page_metadata"]["projection"]
        candidate = queue.prepared(group)
        log = Continuation(queue, group, h, Empty())
        next_row = log.proposal()
        original_row = h.read(h.pin.version, "verified")
        valid(next_row == successor(original_row, candidate.page) and next_row["page"] == original_row["page"]
              and next_row["proof"] != original_row["proof"] and candidate.scope.keys() < view.original.scope.keys(),
              "no_change")
        totals.append(dict(previous=h.pin.version, proposed=next_row["version"],
                           before=len(view.original.scope), retained=len(candidate.scope),
                           links=trial.audit.positions(view,candidate), groups=len(
                               candidate.graph.collection(kind="shared_excerpt")), checksum=key(next_row)))
    current()
    valid(original.sync() == before and inactive() and set(original.readings.pages) == active, "moved")
    return dict(books=len(items), sources=len(cases), eligible=len(active), remaining=len(snapshot["units"]),
                proposed=totals, online=False, written=0, published=False)


def main():
    """Only expose the read-only preview. No changes in service state, accounts or permissions."""
    import fcntl
    import json
    from argparse import ArgumentParser
    from unittest.mock import patch
    from contexts import preflight, session
    from contexts.batch_guard import BatchGuard
    from maintenance import stl_schedule

    parser = ArgumentParser()
    parser.add_argument("after")
    parser.add_argument("proof")
    parser.add_argument("selection")
    args = parser.parse_args()
    if not all(re.fullmatch("[0-9a-f]{64}", k) for k in (args.after, args.proof, args.selection)):
        parser.error("expected three receipt fingerprints")
    stl_schedule.safe_dir(stl_schedule.BROKER)
    with (stl_schedule.BROKER/"book-session.lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(42)
        preflight.main(False)
        def run(check, store):
            report = preview(check, store, args.after, args.proof, args.selection)
            check()
            print(json.dumps(report, sort_keys=True), flush=True)
        with patch.object(session, "TrialGuard", BatchGuard), patch.object(session, "Probe", trial.Foreground):
            session.safe(lambda:session.protected("withdrawal-continuation", False, run))


if __name__ == "__main__":
    main()

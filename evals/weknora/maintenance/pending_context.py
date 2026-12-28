"""Audit the pending section through the actual signed candidate, never the installed app."""
from argparse import ArgumentParser
from collections import Counter
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch


def run(checkpoint):
    bundle = Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
    if (bundle.name != "Resources" or bundle.parent.name != "Contents"
            or bundle.parent.parent.name != "STL-Review.app"
            or not bundle.is_relative_to(Path(os.environ["DEST"]).resolve())):
        raise ValueError("private_candidate_required")
    subprocess.run(["codesign", "--verify", "--strict", str(bundle.parent.parent)], check=True)
    sys.path.insert(0, str(bundle))
    import compilation_status
    from scholar.verify_desk import packaged, valid, sha, key
    from books import verify_qualifier_desk as verifier

    def exercise(check, store, study, directory):
        sys.path.insert(0, str(bundle))
        import book_review_desk as ui, research_desk as app, repeat_desk
        from catalog.services.research import pending_context as hints, scan_dependencies
        from d2_desk_decode import decode
        from django.contrib.auth import get_user_model
        modules = (ui, app, repeat_desk, hints, compilation_status)
        valid(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules), "outside_package")
        state = ui.last(ui.BASE / scan_dependencies.STATUS)
        audit = ui.artifact(checkpoint)
        manifest = {uid:ed for ed, ids in audit["by_edition"].items() for uid in ids}
        seen = {}
        stats = Counter()
        examples = {}
        original = app.serve

        def observe(actor, req):
            response = original(actor, req)
            for block in response["blocks"]:
                uid = block["id"]
                valid(uid in manifest and manifest[uid] in req["editions"], "outside_review")
                if uid in seen:
                    valid(seen[uid] == key(block), "changed_block")
                    continue
                seen[uid] = key(block)
                text = block["text"]
                labels = {p["role"] for p in block["proofs"]}
                valid(len({p["key"] for p in block["proofs"]}) == len(block["proofs"]), "repeated_location")
                for name in ("缺依据","一处多用"):
                    if name in text:
                        examples[name] = manifest[uid]
                for line in text.splitlines():
                    if line.startswith("选段 ") and " 同时列为" in line:
                        stats["collisions"] += 1
                    if line.startswith("提议 ") and " · 缺依据 · " in line:
                        detail = line.split(" · 缺依据 · ", 1)[1]
                        where = {k for k in hints.LABELS.values() if k in detail}
                        stats["checked"] += 1
                        stats["body"] += int("本段" in where)
                        stats["before"] += int("前文" in where)
                        stats["after"] += int("后文" in where)
                        stats["only_context"] += int(bool(where) and "本段" not in where)
                        stats["no_match"] += int(not where)
                        for area in where:
                            prefix = line.split(" · ")[0] + " · " + area + " · "
                            valid(any(r.startswith(prefix) and r.endswith("作用待核") for r in labels),
                                  "missing_link")
                if "暂不提供同文提示" in text:
                    stats["suppressed_cards"] += 1
                    valid(not any("作用待核" in r or "当时可见的语境" in r for r in labels),
                          "disputed_suggestion")
                stats["context_links"] += sum("当时可见的语境" in r for r in labels)
            return response

        with patch.object(app, "serve", observe):
            report = verifier.exercise(check, checkpoint, bundle, "pending")
        valid(seen.keys() == manifest.keys() and len(examples) == 2, "missing_cards")
        actor = get_user_model().objects.get(is_active=True, username="stl-test-admin")
        for phrase, ed in examples.items():
            check()
            payload = observe(actor, dict(op="researchDesk", discourse=True, view="sequence",
                                          section="continuous", mode="book_review", editions=[ed],
                                          query=phrase, focus="pending"))
            decode(payload)
            valid(payload["blocks"] and all(phrase in b["text"] for b in payload["blocks"]), "filter_loss")
            stats["filters"] += 1
        valid(ui.last(ui.BASE / scan_dependencies.STATUS) == state, "layout_moved")
        valid(stats["checked"] == audit["holds"].get("missing_basis", 0)
              == stats["body"] + stats["only_context"] + stats["no_match"]
              and stats["collisions"] == sum(audit["classes"].get(k, 0)
                                             for k in ("multiple_functions", "support_opposition")),
              "incomplete_context_audit")
        from catalog.models import RevisionPage
        from catalog.services.academic_wiki import page_link
        from catalog.services.research.reading_markers import prepare

        branch, receipt = ui.compilation(ui.latest())
        manifest = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
        policy = ui.artifact(state["checkpoint"])
        rejected = get_user_model().objects.get(is_active=True, username="stl-test-reader")
        counts = Counter()
        seen_cards = set()
        exercised = set()
        request = dict(op="researchDesk", discourse=True, view="sequence", section="continuous",
                       mode="book_review", focus="scope_check", query=hints.QUERY)

        def deny(user, data):
            check()
            try:
                original(user,data)
            except (ValueError,PermissionError) as exc:
                valid(str(exc) != "held", "held")
                counts["refused"] += 1
                return
            raise ValueError("accepted_invalid_request")

        reopen = ui.reopen

        def inspect(*args, **kwargs):
            result = reopen(*args, **kwargs)
            valid(args[0]["edition"] == ed, "wrong_edition")
            if ed in exercised:
                return result
            exercised.add(ed)
            for record in args[6]:
                check()
                if not record["entries"]:
                    continue
                _, parents, _ = prepare(result.book,record)
                start = record["context"].index(parents[0])
                stop = start+len(parents)
                windows = []
                for index, ref in enumerate(record["context"]):
                    value = "".join(result.book.verify(ref))
                    if index < start:
                        value = value[-100:]
                    elif index >= stop:
                        value = value[:100]
                    windows.append((value, start<=index<stop))
                matching = []
                for entry in record["entries"]:
                    unit = entry["unit"]
                    uid = unit["id"]
                    if any(p["id"] in policy["contexts"] for p in record["context"]):
                        valid(uid not in result.entries,"dispute_visible")
                        counts["blocked"] += 1
                        continue
                    valid(uid in result.entries,"draft_absent")
                    counts["available"] += 1
                    from difflib import SequenceMatcher
                    locations = {main for value,main in windows for m in
                                 SequenceMatcher(None,unit["statement"],value,autojunk=False).get_matching_blocks()
                                 if sum(ch.isalnum() for ch in value[m.b:m.b+m.size]) >= 6}
                    if locations == {False}:
                        matching.append(uid)
                if matching:
                    expected.append(key([hints.VERSION,hints.QUERY,result.book.snapshot,record["id"],matching]))
                    counts["drafts"] += len(matching)
            return result

        for ed in sorted(receipt["books"]):
            expected, actual = [], []
            req = dict(request, editions=[ed])
            if not counts["refused"]:
                deny(rejected,req)
            item = manifest[ed]["source"]
            while True:
                check()
                with patch.object(ui,"reopen",inspect):
                    page = original(actor,req)
                decode(page)
                counts["responses"] += 1
                for card in page["blocks"]:
                    valid(card["id"] not in seen_cards and "邻句同文" in card["kind"]
                          and "发言者待核" in card["text"] and "本段原句" in card["text"], "wrong_card")
                    seen_cards.add(card["id"])
                    actual.append(card["id"])
                    pages = dict(RevisionPage.objects.filter(document_revision_id=item["rev"],
                                 page_number__in={p["page"] for p in card["proofs"]}).values_list("page_number","text"))
                    for p in card["proofs"]:
                        source = dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=p["page"])])
                        valid(p["edition"] == ed and p["url"] == page_link(source) and p["exact"] and
                              pages[p["page"]][p["start"]:p["end"]] == p["exact"], "wrong_source")
                        counts["segments"] += 1
                cursor = page["cursor"]
                if not cursor:
                    break
                valid(page["blocks"] and len(actual) < len(expected), "cursor_loop")
                req["cursor"] = [cursor["ordinal"],cursor["edition"],cursor["stamp"]]
                if counts["refused"] == 1:
                    deny(actor,dict(req,query="#未引措辞"))
            valid(expected == actual, "wrong_review_order")
            counts["cards"] += len(actual)
        valid(exercised == receipt["books"].keys() and counts["available"]+counts["blocked"]==branch["counts"]["drafts"]
              and ui.compilation(ui.latest())[0]==branch and ui.last(ui.BASE/scan_dependencies.STATUS)==state,
              "wrong_review_totals")
        print("neighbour",dict(counts),flush=True)
        return dict(report, counts=dict(stats), neighbours=dict(counts), layout=state["checkpoint"], publication=False,
                    academic_acceptance=None, modules=[sha(Path(m.__file__)) for m in modules],
                    control=sha(Path(__file__)))

    with (Path.home() / ".local/share/winston-scheduler/book-session.lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Preflight imports the full offline trial stack. Keep that interpreter separate
        # so the review itself can only see the candidate API.
        root = Path(__file__).resolve().parents[3]
        paths = [root / "evals/weknora", root / "api", Path(os.environ["ROOT"])]
        gate = subprocess.run([sys.executable, "-B", "-c", "from contexts import preflight; preflight.main(False)"],
                              cwd=root, env=dict(os.environ, ST=str(root),
                                                 PYTHONPATH=os.pathsep.join(map(str, paths))))
        if gate.returncode:
            raise SystemExit(gate.returncode)
        packaged("pending-context", exercise)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("checkpoint")
    run(parser.parse_args().checkpoint)

"""Freeze source selection before reading. Private note and withdrawal checks, no publication."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import time

from d2_work import shelf
from d2_voice_control import main
from deep_read import SHA


STRATA = ("definition", "speaker", "negation", "condition", "reported", "objection")


def select(item, part, target, check):
    """Draw by source fingerprint within the assigned stratum. No retrieval answers or model labels."""
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import scholarly_context as ctx
    ensure(all(part["source"][k] == item[k] for k in ("work","edition","asset","rev","revision","scope","access")) and
           part["protocol"] == ctx.PROTOCOL and part["classification"] == "navigation_only",
           "invalid_edition")
    best = None
    for page, uid, checksum, row in ctx.browse(part["pages"], "any", None, check):
        a, b, marks, _ = row
        if not 24 <= b-a <= 140 or not marks:
            continue
        roles = [ctx.ROLES[k] for k, _, _ in marks]
        rank = (target not in roles, digest(["source-audit-1", item["rev"], uid, a, b]))
        if best is None or rank < best[0]:
            best = (rank, dict(edition=item["edition"], page=page, uid=uid, checksum=checksum, row=row,
                               requested=target, selected=target if target in roles else "fallback"))
    ensure(best, "no_readable_sample")
    return best[1]


def verify_note(book, result, proof, actor):
    from catalog.services.academic_notebook import Notebook
    from catalog.services.academic_reading import digest, ensure
    from reading.academic_reference import research_reference
    refs = {proof["id"]: proof}
    unit = result["unit"]
    check = dict(trace=None, removed=0, positions=[])
    if unit:
        ed = book.source["edition"]
        notebook = Notebook([unit], {ed: book})
        ensure(set(notebook.notes) == {unit["id"]} and not notebook.graph.collection(kind="reading_lead"),
               "unsafe_projection")
        refs = notebook.proofs
        check["trace"] = digest(notebook.dependency_map())
        for source in refs:
            after = Notebook([unit], {ed: book}, withdrawn=[source])
            ensure(not after.graph.nodes and notebook.notes[unit["id"]] in notebook.graph.affected([source]),
                   "stale_note")
            check["removed"] += 1
        ensure(check["trace"] == digest(Notebook([unit], {ed: book}).dependency_map()), "changed_history")
    for rid, ref in refs.items():
        reopened = research_reference(actor, book, ref)
        ensure(reopened["proof"] == rid and reopened["source_status"] == "available", "cannot_reopen")
        check["positions"].append(rid)
    return check


def run(check, store, serial):
    items, access, scope = shelf(check)
    import context_desk
    from django.contrib.auth import get_user_model
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.academic_reading import authorized_volume, digest, ensure
    from catalog.services.retrieval import source_reading as sr, scholarly_context as ctx

    actor = get_user_model().objects.get(username="stl-test-admin", is_active=True)
    manifest = context_desk.artifact(context_desk.MANIFEST)
    works = {r["work"] for r in items}
    index = MentionIndex(vocabulary(works))
    people = [e["term"] for e in index.entries.values() if e["kind"] == "person"]
    ensure(manifest["scope"] == SHA and index.fingerprint == manifest["lexicon"]
           and sha256(Path(ctx.__file__).read_bytes()).hexdigest() == manifest["code"], "changed_snapshot")
    protocol = sha256(Path(sr.__file__).read_bytes()).hexdigest()
    design = dict(scope=SHA, model=serial.identity, rules=protocol, prompt=digest(sr.INSTRUCTION),
                  guide=context_desk.MANIFEST, runner=sha256(Path(__file__).read_bytes()).hexdigest())
    # The first four books come from the agreed reading order. All other editions remain in scope.
    priority = [2, 35, 46, 4]
    order = priority + [n for n in range(1, len(items)+1) if n not in priority]
    samples = []
    for j, n in enumerate(order):
        check()
        item = items[n-1]
        pointer = manifest["books"][item["edition"]]
        part = context_desk.artifact(pointer["key"], pointer["body"])
        samples.append(select(item, part, STRATA[j % len(STRATA)], check))
    ensure(len({s["edition"] for s in samples}) == len(items) == 58, "missing_edition")
    plan = dict(design, samples=samples, order=order, score=None, automatic_promotion=False)
    seal = digest(plan)
    scope()
    store.put(seal, plan)
    print("sample plan", seal, Counter(s["selected"] for s in samples), flush=True)
    outputs, stats, flags = [], Counter(), Counter()
    kinds, voices, modes = Counter(), Counter(), Counter()
    for j, (sample, n) in enumerate(zip(samples, order, strict=True)):
        scope()
        if j % 4 == 0:
            ensure(MentionIndex(vocabulary(works)).fingerprint == index.fingerprint, "terms_changed")
            if j:
                time.sleep(.4)
        item = items[n-1]
        book = authorized_volume(item, access, check, raw_only=True)
        page = book.pages[sample["page"]-1]
        ensure((page.key, page.checksum) == (sample["uid"], sample["checksum"]), "wrong_page")
        row = sample["row"]
        ctx.verify_row(page.text, row, index.entries)
        proof = book.evidence([(page.number, row[0], row[1])])
        request, shape = sr.prepare(book, proof, people)
        key = digest([sr.VERSION, serial.identity, proof["id"], sr.INSTRUCTION, request, shape])
        def current():
            scope()
            actor.refresh_from_db()
            context_desk.access(actor)
            _, _, selected = context_desk.authorized(actor, manifest, [item["edition"]])
            ensure(all(book.source[k] == v for k,v in selected[item["edition"]].items()), "lost_scope")
        current()
        raw = serial.next("source-voice", key, request, shape, current)
        if raw is None:
            break
        result = sr.project(book, proof, request, raw, serial.identity, key, people=people)
        trace = verify_note(book, result, proof, actor)
        current()
        record = dict(plan=seal, edition=item["edition"], input=key, reply=digest(raw),
                      proof=proof, output=result, validation=trace, submitted=False)
        store.put(digest(record), record)
        outputs.append(digest(record))
        stats.update(read=1, notes=int(bool(result["unit"])), context_needed=int(not result["unit"]),
                     selected_scope=int(raw["limit"] > 0), named=int(raw["speaker"] != "0"),
                     reopened=len(trace["positions"]), withdrawal_tests=trace["removed"])
        flags.update(result["flags"])
        kinds[raw["kind"]] += 1
        voices[raw["voice"]] += 1
        modes[raw["mode"]] += 1
        if j%4 == 3 or j+1 == len(items):
            print("checked", j+1, "calls", serial.calls, flush=True)
    scope()
    ensure(MentionIndex(vocabulary(works)).fingerprint == index.fingerprint, "terms_changed")
    report = dict(plan=seal, samples=outputs, counts=dict(stats), flags=dict(flags), kinds=dict(kinds),
                  voices=dict(voices), modes=dict(modes), pending=len(samples)-len(outputs),
                  human_labels=None, retrieval_eligible=False, publication_eligible=False)
    receipt = digest(report)
    store.put(receipt, report)
    scope()
    return dict(receipt=receipt, **{k:v for k,v in report.items() if k!="samples"})


if __name__ == "__main__":
    main(run, "d2-voice-books")

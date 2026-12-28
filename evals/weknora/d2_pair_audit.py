"""Independent positional diagnostics for the sealed examples. No scoring or tuning."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time

from d2_work import BASE, TrialGuard, desk, shelf
from deep_read import SHA
from d2_context_check import DOSSIERS


SEPARATORS = re.compile(r"[,，；;：:。！？!?\n]")


def separation(text, term, cues, side):
    """Measure raw gaps to the closest contributing trigger, keeping both distances."""
    left, right = term
    roles = {"definition"} if side == 0 else {"condition", "revision", "objection"}
    choices = []
    for name, _, start, end in cues:
        if name not in roles:
            continue
        gap = text[right:start] if right <= start else text[end:left] if end <= left else ""
        choices.append((len(gap), len(SEPARATORS.findall(gap)), name, start))
    if not choices:
        raise ValueError("no matching cue")
    length, breaks, role, _ = min(choices)
    return dict(distance=length, breaks=breaks, trigger=role)


def inspect(check):
    items, _, scope = shelf(check)
    import context_desk
    from theory_jobs import Archive
    from catalog.models import RevisionPage
    from catalog.services.academic_links import vocabulary, MentionIndex
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.retrieval import scholarly_context as ctx

    allowed = {item["edition"]: item for item in items}
    works = {item["work"] for item in items}
    index = MentionIndex(vocabulary(works))
    manifest = context_desk.artifact(context_desk.MANIFEST)
    frozen = context_desk.artifact(DOSSIERS)
    ensure(frozen["scope"] == SHA and frozen["guide"] == context_desk.MANIFEST and
           index.fingerprint == manifest["lexicon"] and ctx.PROTOCOL == manifest["protocol"],
           "changed_inputs")
    counts = defaultdict(Counter)
    records = []
    distinct = set()
    with Archive(BASE/"artifacts") as store:
        for i, key in enumerate(frozen["pages"]):
            check()
            if i % 12 == 0:
                scope()
                time.sleep(.15)
            data = context_desk.artifact(key)
            entry = data["listing"]
            for sample in data["samples"]:
                pair = sample["pair"]
                mode = pair["group"]
                tally = counts[mode]
                sides = []
                for side, note in enumerate(sample["notes"]):
                    check()
                    item = allowed[note["edition"]]
                    source = RevisionPage.objects.only("content_hash", "text").get(
                        document_revision_id=item["rev"], page_number=note["page"])
                    text = source.text
                    ensure(digest(text) == source.content_hash, "page_integrity")
                    word = index.entries[note["term"]]
                    ensure((word["kind"], word["target"]) == (entry["kind"], entry["target"]),
                           "different_object")
                    a, b = note["span"]
                    x, y = note["occurrence"]
                    marks = [[ctx.ROLES.index(role), l, r] for role, _, l, r in note["cues"]]
                    ctx.verify_row(text, [a, b, marks, [[note["term"], x, y]]], index.entries)
                    def proof(l, r):
                        return digest([item["rev"], [(str(source.pk), l, r, digest(text[l:r]))]])
                    ensure(a <= x < y <= b and note["parents"] == [digest(["mention", proof(x, y), note["term"]])]
                           and note["refs"] == list(dict.fromkeys([proof(x, y), proof(a, b),
                           *(proof(l, r) for _, _, l, r in note["cues"])])), "wrong_source")
                    row = separation(text, (x, y), note["cues"], side)
                    distinct.add(proof(a, b))
                    tally.update(sides=1, separated=int(row["breaks"] > 0),
                                 no_gap=int(row["distance"] == 0))
                    tally[("second" if side else "first")+"_separated"] += int(row["breaks"] > 0)
                    sides.append(dict(note=note["id"], **row))
                ensure(len(sides) == 2, "incomplete_pair")
                any_break = any(s["breaks"] for s in sides)
                tally.update(pairs=1, either_separated=int(any_break),
                             both_separated=int(all(s["breaks"] for s in sides)),
                             both_unseparated=int(not any_break))
                if entry["kind"] == "knowledge_node":
                    tally.update(node_pairs=1, node_pairs_with_break=int(any_break))
                records.append(dict(pair=pair["id"], mode=mode, sides=sides))
        scope()
        ensure(MentionIndex(vocabulary(works)).fingerprint == index.fingerprint, "changed_vocab")
        ensure(all(counts[m]["pairs"] == frozen["counts"][m] for m in context_desk.PAIR_MODES),
               "missing_pair")
        report = dict(dossiers=DOSSIERS, counts=dict(counts), distinct=len(distinct),
                      code=sha256(Path(__file__).read_bytes()).hexdigest(), diagnostics=records,
                      semantic_labels=None, model_calls=0)
        key = digest(report)
        store.put(key, report)
        scope()
    return dict(counts=dict(counts), distinct=len(distinct), receipt=key)


if __name__ == "__main__":
    os.umask(0o077)
    desk.verify_directory(BASE)
    try:
        with TrialGuard(BASE, "context-pair-audit") as monitor:
            def check():
                monitor.check()
                if desk.request(BASE) != "release":
                    raise InterruptedError("operator")
            result = inspect(check)
        print(json.dumps(result))
    except InterruptedError:
        raise SystemExit(42)

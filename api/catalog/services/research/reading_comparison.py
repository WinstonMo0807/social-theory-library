"""Compare private machine readings of the very same sentences, without scoring truth.

Inputs must be freshly bound by ordered_compilation using the current source.
Compare multiplicities and claim-to-clause assignments, independent of packet splits.
Only counts and stable local references leave the checker. Never publish this output.
"""
from collections import Counter, defaultdict

from ..academic_reading import digest, ensure
from ..retrieval import ordered_compilation as oc, ordered_wiki


FIELDS = ("kind", "question", "statement", "scope", "suggested_voice", "stance")


def _profile(book, records, check, resolve):
    ensure(records, "missing_reading")
    view = oc.project(book, records)
    start = cursor = records[0]["start"]
    sentences = []
    claims = defaultdict(Counter)
    members = defaultdict(list)
    for record in records:
        check()
        source = record["source"]
        ensure(cursor == record["start"] < record["stop"]
               and len(record["coverage"]) == record["stop"] - cursor
               and source["state"] == "machine_candidate" and source["approval"] == "unreviewed"
               and source["voice"] == "未明", "invalid_reading")
        cursor = record["stop"]
        parent = tuple(source[k] for k in ("edition", "model", "initial", "initial_response"))
        for line in record["coverage"]:
            sentences.append((parent, line["id"], line["label"]))
            claims["coverage"][line["id"], line["state"]] += 1
        if record["check"]:
            claims["open_questions"][record["start"], cursor, digest(record["check"])] += 1
        if record["holds"]:
            ensure(resolve is not None, "unresolved_holds")
            answer = resolve(source["input"])
            ensure(answer and answer["input"] == source["input"] and digest(answer) == source["response"],
                   "changed_hold")
            suggestions = answer["reply"]["判断"]
            for pos, reason in record["holds"]:
                ensure(type(pos) is int and 0 <= pos < len(suggestions), "unbound_hold")
                claims["holds"][record["start"], cursor, reason, digest(suggestions[pos])] += 1

        for entry in record["entries"]:
            check()
            unit = entry["unit"]
            ordered_wiki.selected_dependencies(view, entry)
            evidence = []
            for p in entry["selected"]:
                book.verify(p["ref"])
                book.verify(p["parent"])
                ensure(p["role"] in oc.FUNCTIONS.values(), "unknown_role")
                evidence.append((p["role"], p["ref"]["id"], p["parent"]["id"]))
            basis = tuple(sorted(pid for role, pid, _ in evidence if role == "supports"))
            ensure(basis, "no_basis")
            text = digest([unit["question"], unit["statement"]])
            # Preserve both directions. Two readings of one quote must not collapse.
            by_claim = digest([basis, text])
            for field in FIELDS:
                anchor = basis if field in ("question", "statement") else by_claim
                claims[field][anchor, digest(unit[field])] += 1
            for role, pid, line in evidence:
                claims[role][by_claim, pid, line] += 1
            key = digest([[unit[k] for k in FIELDS], sorted(evidence)])
            claims["judgments"][key] += 1
            members[key].append(unit["id"])
            claims["attention"][key, digest([unit["review_flags"], unit["revisit"]])] += 1
            context = [e["ref"]["id"] for e in unit["evidence"] if e["role"] == "context"]
            claims["context"][key, digest(context)] += 1
    return (start, cursor, sentences), claims, members


def compare(book, before, after, check, *, resolve=None):
    """An exact match describes the output, not the interpretation's validity."""
    check()
    left, prior, a = _profile(book, before, check, resolve)
    right, next_, b = _profile(book, after, check, resolve)
    ensure(left == right, "different_sentences")
    changes = {}
    for field in sorted(prior.keys() | next_.keys()):
        old, new = prior[field], next_[field]
        if old != new:
            changes[field] = dict(absent=sum((old-new).values()), added=sum((new-old).values()))
    # A local operator can resolve the affected work drafts under current access.
    # If identical duplicates cannot be disambiguated, keep the entire group.
    changed = sorted(k for k in a.keys() | b.keys() if len(a.get(k, ())) != len(b.get(k, ())))
    check()
    return dict(sentences=len(left[2]), before=sum(map(len, a.values())), after=sum(map(len, b.values())),
                differences=changes, affected=[dict(before=a.get(k, []), after=b.get(k, [])) for k in changed],
                academic_acceptance=None, publication=False)

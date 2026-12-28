"""Compare a replayed reading with a fresh reading of the same selectable text.

Only the missing ends of immediate neighbours are restored. No previous
question, paraphrase, selected clause, cue or expected answer goes to the model.
The caller reauthorizes the edition and replays the original before each use.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from ..retrieval import ordered_compilation as oc
from . import reading_context as rc

VERSION = "complete-neighbours-1"
STATUS = "context-reread.status.jsonl"
FIELDS = ("kind", "question", "statement", "suggested_voice", "stance", "scope")


def sources(book, record):
    source = record["source"]
    keys = {book.source[k] for k in ("work", "edition", "rev", "revision", "asset")}
    keys.update([record["id"], source["initial"], source["initial_response"],
                 source["input"], source["response"]])
    if "retry_of" in source:
        keys.add(source["retry_of"])
    if book.source.get("scope"):
        keys.add(book.source["scope"])
    for ref in record["context"]:
        keys.add(ref["id"])
        keys.update(s["page_id"] for s in ref["segments"])
    for entry in record["entries"]:
        keys.add(entry["unit"]["id"])
        keys.update(v["ref"]["id"] for v in entry["selected"])
    return keys


def prepare(book, rows, record, *, withdrawn=()):
    """Return a fresh request and the exact missing ranges. Full requests cost zero."""
    info = record["source"]
    ensure(sources(book, record).isdisjoint(withdrawn), "withdrawn")
    ensure(record["id"] == digest({k:v for k,v in record.items() if k != "id"})
           and info["protocol"] == oc.VERSION and info["edition"] == book.source["edition"]
           and info["state"] == "machine_candidate" and info["approval"] == "unreviewed"
           and not any(info[k] for k in ("publication_eligible", "retrieval_eligible", "speaker_verified")),
           "invalid_record")
    body = rc._input(book, rows, record)
    a, b, model = record["start"], record["stop"], info["model"]
    method = oc.retry_request if "retry_of" in info else oc.request
    original, prompt, old, shape, limit = method(book, rows, a, b, model)
    ensure(old == body and original == info["input"], "different_request")
    expanded = dict(body)
    additions = {}
    for side, index in (("前文", a-1), ("后文", b)):
        if not (0 <= index < len(rows) and rows[index].stream == rows[a].stream):
            ensure(not old[side], "unexpected_neighbour")
            continue
        ref = rows[index].proof
        full = "".join(book.verify(ref))
        size = len(old[side])
        ensure(size and (full.endswith(old[side]) if index < a else full.startswith(old[side])),
               "wrong_neighbour")
        if size < len(full):
            lo, hi = (0, len(full)-size) if index < a else (size, len(full))
            missing = rc.look.narrow(book, ref, lo, hi)
            ensure(missing["id"] not in withdrawn, "withdrawn")
            additions[side] = missing
            expanded[side] = full
    if not additions:
        return None, {}
    request = oc.cr.rv.call(book, model, [VERSION, original, record["context"]],
                            prompt, expanded, shape, limit)
    ensure(request[0] not in withdrawn, "withdrawn")
    return request, additions


def _roles(entry):
    return sorted((p["ref"]["id"], p["role"]) for p in entry["selected"])


def differences(before, after):
    """Compare sets of direct excerpts. Never align by array index or guessed meaning."""
    buckets = defaultdict(lambda: ([], []))
    for i, entries in enumerate((before, after)):
        for entry in entries:
            refs = tuple(k for k, role in _roles(entry) if role == "supports")
            ensure(refs, "no_support")
            buckets[refs][i].append(entry)
    for refs, (left, right) in sorted(buckets.items()):
        fields = []
        if not left:
            state = "added_basis"
        elif not right:
            state = "absent_basis"
        elif len(left) != 1 or len(right) != 1:
            state = "multiple"
        else:
            fields = [f for f in FIELDS if left[0]["unit"][f] != right[0]["unit"][f]]
            if _roles(left[0]) != _roles(right[0]):
                fields.append("roles")
            state = "changed" if fields else "same"
        yield dict(basis=list(refs), before=[e["unit"]["id"] for e in left],
                   after=[e["unit"]["id"] for e in right], state=state, fields=fields)


def bind(book, rows, record, answer, *, withdrawn=()):
    """Validate a private comparison independently. Neither version overwrites the other."""
    req, additions = prepare(book, rows, record, withdrawn=withdrawn)
    ensure(req is not None, "already_complete")
    prior = record["source"]
    raw = oc.cr.rv.reply(req, prior["model"], answer)
    ensure(type(raw) is dict and raw.keys() == {"判断", "待查"} and type(raw["判断"]) is list
           and oc._text(raw["待查"], 80), "wrong_reply")
    source = dict(prior, protocol=VERSION, input=req[0], response=digest(answer),
                  original_record=record["id"], original_input=prior["input"])
    source.pop("retry_of", None)
    spec = req[3]["properties"]["判断"]["items"]["properties"]
    focus = rows[record["start"]:record["stop"]]
    _, parts = oc.clauses.sections(book, focus)
    signals = {r.proof["id"]:r for r in focus}
    labels = {c["id"]:c["label"] for c in record["coverage"]}
    entries, holds, seen = [], [], set()
    for i, item in enumerate(raw["判断"]):
        signature = digest(item)
        try:
            ensure(signature not in seen, "repeated")
            seen.add(signature)
            unit, chosen = oc._unit(book, item, spec, parts, labels, record["context"], source, i, signals)
        except ValueError as error:
            if str(error) not in {"fields","codes","category","text","same_clause","missing_basis","repeated"}:
                raise
            holds.append([i, str(error)])
            continue
        entries.append(dict(unit=unit, selected=chosen))
    dependencies = sources(book, record) | {req[0], source["response"]}
    dependencies.update(r["id"] for r in additions.values())
    for entry in entries:
        dependencies.add(entry["unit"]["id"])
        dependencies.update(s["ref"]["id"] for s in entry["selected"])
    data = dict(source=source, added=additions, entries=entries, holds=holds, check=raw["待查"],
                differences=list(differences(record["entries"], entries)), dependencies=sorted(dependencies))
    stamp = digest(data)
    ensure(stamp not in withdrawn and dependencies.isdisjoint(withdrawn), "withdrawn")
    return dict(data, id=stamp)


def reopen(book, rows, record, binding, fetch, *, withdrawn=()):
    """Resolve a receipt only against its original, still-visible evidence."""
    request, additions = prepare(book, rows, record, withdrawn=withdrawn)
    ensure(request and binding["input"] == request[0] and binding["record"] == record["id"]
           and binding["added"] == {k:v["id"] for k,v in additions.items()}, "changed_reading")
    state = binding["state"]
    if state == "pending":
        return None
    if state == "incomplete":
        failed = fetch(binding["failure"])
        ensure(failed == dict(version=VERSION, input=request[0], issue="incomplete"), "wrong_failure")
        return None
    ensure(state == "compared" and binding["response"] not in withdrawn
           and binding["comparison"] not in withdrawn, "inactive_comparison")
    answer = fetch(request[0], binding["response"])
    result = bind(book, rows, record, answer, withdrawn=withdrawn)
    ensure(result["id"] == binding["comparison"] and result["source"]["response"] == binding["response"],
           "wrong_comparison")
    return result

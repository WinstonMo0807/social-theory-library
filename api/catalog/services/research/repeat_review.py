"""Replay a redundant OCR/LLM evidence assignment in a separate private review queue."""
from ..academic_reading import digest, ensure
from ..retrieval import ordered_compilation as oc

VERSION = "repeat-review-1"


def unique_roles(raw, parts):
    """Remove repetitions in one list only. Preserve every other word, order and assignment."""
    out, owners, changes = dict(raw), {}, []
    for field in oc.FUNCTIONS:
        ensure(type(raw[field]) is list, "codes")
        out[field] = []
        for i, code in enumerate(raw[field]):
            ensure(type(code) is str and code in parts, "codes")
            previous = owners.setdefault(code, field)
            ensure(previous == field, "multiple_roles")
            if code in out[field]:
                changes.append([field, i, code])
            else:
                out[field].append(code)
    ensure(changes, "unchanged")
    return out, changes


def review(book, record, packet, rows, model, answer, position):
    """Return handles for reproducible checks, never a replacement model response or a publishable node."""
    a, b = record["start"], record["stop"]
    ensure(type(position) is int and [position,"same_clause"] in record["holds"], "wrong_hold")
    ensure(record == oc.bind(book,rows,packet,a,b,model,answer), "stale_record")
    source = record["source"]
    method = oc.retry_request if source.get("retry_of") else oc.request
    request = method(book, rows, a, b, model)
    raw = oc.cr.rv.reply(request,model,answer)
    _, parts = oc.clauses.sections(book, rows[a:b])
    proposed, repeats = unique_roles(raw["判断"][position], parts)
    spec = request[3]["properties"]["判断"]["items"]["properties"]
    signals = {r.proof["id"]:r for r in rows[a:b]}
    labels = {mid:role for mid,role in packet.roles if mid in signals}
    unit, selected = oc._unit(book, proposed, spec, parts, labels, record["context"], source,
                              position, signals)
    ensure(not unit["speaker_verified"] and not unit["retrieval_eligible"] and not unit["publication_eligible"]
           and unit["approval"] == "unreviewed" and unit["state"] == "machine_candidate", "unsafe_projection")
    evidence = []
    for choice in selected:
        book.verify(choice["ref"])
        book.verify(choice["parent"])
        evidence.append([choice["role"],choice["ref"]["id"],choice["parent"]["id"]])
    ensure(any(role == "supports" for role,_,_ in evidence), "no_support")
    # Normalizing a code can collapse two previously different suggestions in a reply.
    other = {digest(x) for n,x in enumerate(raw["判断"]) if n != position}
    ensure(digest(proposed) not in other, "duplicate_proposal")
    return dict(protocol=VERSION, packet=record["id"], position=position, response=source["response"],
                original=digest(raw["判断"][position]), proposed=digest(proposed), edits=repeats,
                evidence=evidence, revisit=unit["revisit"], status="held_for_review",
                retrieval_eligible=False, publication_eligible=False)

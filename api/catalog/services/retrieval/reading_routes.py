"""A private finding aid over source positions in the reading notebook.

No generated question, paraphrase, proposed attribution or approval is indexed.
A cross-reference never adds a vote. It can direct a reader to a distinct passage
with its own current source. Callers must re-open current documents before use.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import excerpt_readback as rb
from .scholarly_context import signals, ROLES
from .section_recall import terms
from .wiki_match import FILLER

VERSION = "reading-routes-1"


def source_ids(ref):
    return {ref["id"], ref["work"], ref["edition"], ref["asset"], ref["rev"], ref["revision"],
            *(part["page_id"] for part in ref["segments"])}


def source_paths(book, records, view):
    """Separate dependencies per interpretation even when the selected passage is shared."""
    paths = {}
    for record in records:
        source = record["source"]
        required = {record["id"], source["input"], source["response"], source["initial"],
                    source["initial_response"]}
        if source.get("retry_of"):
            required.add(source["retry_of"])
        for ref in record["context"]:
            book.verify(ref)
            required.update(source_ids(ref))
        for entry in record["entries"]:
            unit = entry["unit"]
            uid = unit["id"]
            ensure(unit["edition"] == book.source["edition"] and uid in view.notes
                   and unit["state"] == "machine_candidate" and unit["approval"] == "unreviewed"
                   and unit.get("owner") is None and not any(unit[k] for k in
                   ("speaker_verified", "retrieval_eligible", "publication_eligible")), "wrong_source")
            parents = required | {uid, view.notes[uid]}
            for e in unit["evidence"]:
                book.verify(e["ref"])
                parents.update(source_ids(e["ref"]))
            for selection in entry["selected"]:
                ref = selection["ref"]
                book.verify(ref)
                key = (uid, ref["id"])
                ensure(key not in paths, "duplicate_selection")
                paths[key] = dict(source=ref, unit=uid, deps=sorted(parents | source_ids(selection["parent"])))
    return paths


def comparisons(book, rows, graph, paths):
    """Both ends of a comparison are required, including the original lookup form."""
    for row in rows:
        link = row["record"]
        ensure(graph.nodes[link["id"]] == link and link["meaning"] == "unverified"
               and not link["retrieval_eligible"] and not link["publication_eligible"], "unsafe_link")
        form = graph.nodes[link["origin"]]
        path = paths[(form["unit"], form["refs"][-1])]
        seed = path["source"]
        target = row["line"]
        for name in ("word", "signal", "line"):
            book.verify(row[name])
        ensure(target["id"] == link["target"] and target["edition"] == book.source["edition"]
               and form["edition"] == seed["edition"] and seed["id"] in form["refs"], "lost_end")
        deps = {link["id"], form["id"], *link["parents"], *form["refs"], *link["refs"]}
        yield dict(unit=path["unit"], source=seed, target=target, deps=sorted(deps),
                   cue=link["cue"], edge=link["id"], word=row["word"]["id"], signal=row["signal"]["id"])


def tokens(text):
    return {digest([VERSION,t]) for t in terms(text) if t not in FILLER}


def compile_volume(book, links, refs, generation, check):
    """Retain character ranges and term keys only. Never concatenate search-hit text."""
    unique = {}
    for link in links:
        proof = link.get("target", link["source"])
        ensure(proof["edition"] == book.source["edition"] and
               unique.setdefault(proof["id"], proof) == proof, "wrong_target")
    mapped = rb.from_windows(book, unique.values(), refs, generation=generation)
    positions = {}
    for uid, hit in sorted(mapped.items()):
        check()
        proof = unique[uid]
        text = "".join(hit["segments"])
        loc = hit["coverage"]
        # For split excerpts preserve every window, but don't pretend that any one
        # is the entire quote. A page reader reopens the original proof directly.
        overlap = defaultdict(int)
        for row in loc["ranges"]:
            for a, b, doc in row["pieces"]:
                overlap[doc] += b-a
        docs = sorted(overlap, key=lambda k:(k not in loc["whole"], -overlap[k], k))
        ensure(docs and all(refs[k]["edition"] == proof["edition"] for k in docs), "no_anchor")
        positions[uid] = dict(proof=proof, words=sorted(tokens(text)),
                              cues=sorted({ROLES[k] for k, _, _ in signals(text, 0)}),
                              windows=docs, whole=loc["whole"], spaces=len(hit["source_spaces"]))
    records = []
    for link in links:
        target = link.get("target", link["source"])["id"]
        if target not in positions:
            continue
        records.append(dict(origin=link["source"]["id"], end=target, unit=link["unit"],
                            origin_edition=link["source"]["edition"], deps=link["deps"],
                            edge=link.get("edge"), cue=link.get("cue")))
    used = {doc for row in positions.values() for doc in row["windows"]}
    return dict(version=VERSION, generation=generation, edition=book.source["edition"],
                revision=book.source["revision"], snapshot=book.snapshot, positions=positions, paths=records,
                documents={uid:refs[uid] for uid in sorted(used)}, unavailable=sorted(unique.keys()-positions.keys()))

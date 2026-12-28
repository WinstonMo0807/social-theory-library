"""Review distant passages that could complicate a locally grounded interpretation.

Compile only after re-opening each authorized origin notebook. Do not turn a
word shared with a remote context into a knowledge assertion or a ranking boost.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass

from ..academic_reading import digest, ensure
from ..academic_links import ResearchLinks
from . import argument_return as ar

VERSION = "continuity-links-1"
CUES = {"definition","condition","revision","objection","note","negation"}


@dataclass(frozen=True)
class Probe:
    note: str
    snapshot: str
    block: str
    ref: dict
    word: str
    keys: frozenset
    first: int
    last: int


def probes(book, notebook, run):
    """Keep the confirmed characters and position, never the model's surrounding wording."""
    for note,block in notebook.notes.items():
        node = notebook.graph.nodes[note]
        word = node["term"]
        if not (2 <= len(word) <= 32 and any(c.isalpha() for c in word)):
            continue
        ensure(node["edition"] == book.source["edition"] and node["state"] == "machine_candidate"
               and node["approval"] == "unreviewed" and not node["retrieval_eligible"], "wrong_draft")
        origins = [e["ref"] for e in node["evidence"] if e["role"]=="supports"]
        ensure(origins and node["mentions"], "unsupported_word")
        ref = node["mentions"][0]
        ensure(ref["id"] in notebook.proofs and "".join(book.verify(ref)) == word and
               any(all(any(s["page_id"] == part["page_id"] and s["start"] <= part["start"]
                           and part["end"] <= s["end"] for s in r["segments"]) for part in ref["segments"])
                   for r in origins), "foreign_word")
        keys = set()
        for r in origins:
            keys.update(ar.terms("".join(book.verify(r))))
        keys.difference_update(ar.terms(word))
        yield Probe(note,book.snapshot,block,ref,word,frozenset(keys),run["start"][0],run["end"][0])


def scan(book, seeds, check):
    """One page sweep per allowed volume. Count all matches and retain one example per cue and note."""
    by_term = defaultdict(list)
    keys = set()
    for seed in seeds:
        if seed.ref["edition"] == book.source["edition"]:
            ensure(book.snapshot == seed.snapshot and "".join(book.verify(seed.ref)) == seed.word,
                   "different_origin")
        by_term[seed.word].append(seed)
        keys.update(seed.keys)
    best = {}
    stats = Counter()
    for page in book.pages:
        if page.number % 16 == 1:
            check()
        terms = [t for t in by_term if t in page.text]
        if not terms:
            continue
        stats["pages_with_form"] += 1
        raw = (page.number,page.key,page.text,page.checksum)
        for row in ar.scan(raw,book.source,terms,keys):
            hits = {ar.cues.ROLES[k] for k,_,_ in row["marks"]}
            for term, pos in row["matches"]:
                stats["form_lines"] += 1
                for seed in by_term[term]:
                    if seed.ref["edition"] == row["edition"]:
                        if seed.first <= page.number <= seed.last:
                            continue
                        kind = "within"
                    elif seed.ref["work"] == book.source["work"]:
                        kind = "edition"
                    else:
                        kind = "across"
                    if not CUES.intersection(hits):
                        continue
                    stats["cued_pairs_"+kind] += 1
                    overlap = sorted(seed.keys.intersection(row["shared"]))
                    for cue in CUES.intersection(hits):
                        priority = (len(overlap),row["key"])
                        key = (seed.note,cue)
                        if key not in best or priority > best[key][0]:
                            best[key] = (priority,kind,seed,dict(row,matches=[[term,pos]]),sorted(hits))
    candidates = []
    for (note,cue), (priority,kind,seed,row,signals) in sorted(best.items()):
        check()
        bound = ar.bind(book,dict(hit=row,signals=signals,purpose="other"),digest([VERSION,note,cue]))
        phrase, = bound["mentions"]
        signal, = (s["ref"] for s in bound["signs"] if s["kind"] == cue)
        target = bound["line"]
        ensure(book.verify(phrase)==[seed.word] and book.verify(signal)[0], "changed_remote_term")
        evidence = [seed.ref["id"],target["id"],phrase["id"],signal["id"]]
        record = dict(kind="reading_comparison",state="machine_candidate",parents=[seed.block],
                      origin=note,target=target["id"],edition=target["edition"],direction=kind,
                      cue=cue,shared=priority[0],refs=list(dict.fromkeys(evidence)),meaning="unverified",
                      source=VERSION,publication_eligible=False,retrieval_eligible=False)
        record["id"] = digest(record)
        candidates.append(dict(record=record, line=target, word=phrase, signal=signal))
        stats["selected_"+kind] += 1
    check()
    return candidates,dict(stats)


def graph(origins, candidates, *, withdrawn=()):
    """Dependency view over live, revalidated inputs only. No stored links accepted from clients."""
    nodes, proofs = [], {}
    for notes in origins:
        nodes.extend(notes.graph.nodes.values())
        proofs.update(notes.proofs)
    by_id = {v["id"]:v for v in nodes}
    for entry in candidates:
        row = entry["record"]
        ensure(row["source"] == VERSION and row["meaning"] == "unverified" and
               not row["publication_eligible"] and not row["retrieval_eligible"] and
               digest({k:v for k,v in row.items() if k!="id"}) == row["id"], "modified_link")
        note = by_id.get(row["origin"])
        parent = by_id.get(row["parents"][0])
        if not note or not parent:
            continue
        ensure(parent["kind"]=="wiki_block" and parent["about"] == note["id"] and
               row["refs"][0] in note["refs"], "unrelated_note")
        referred = [entry[k] for k in ("line","word","signal")]
        ensure(row["target"] == referred[0]["id"] and
               row["refs"] == list(dict.fromkeys([row["refs"][0],*[p["id"] for p in referred]])),
               "different_ref")
        proofs.update((p["id"],p) for p in referred)
        nodes.append(row)
    return ResearchLinks(nodes,proofs,withdrawn=withdrawn)

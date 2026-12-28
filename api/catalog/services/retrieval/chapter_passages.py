"""Compare other sections using the already authorized passage index. Private navigation only."""
from collections import Counter, defaultdict
from math import isfinite, sqrt

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from . import chapter_lookups as look

VERSION = "chapter-passages-1"
LIMIT = 3


def intervals(book, thread, atlas, rows):
    """Never clip a crossing window and then use the embedding for its whole text."""
    ensure(atlas["snapshot"] == book.snapshot, "wrong_volume")
    limits = {}
    for i in thread.group["runs"]:
        run = atlas["runs"][i]
        book.verify(run["title"])
        top, = run["title"]["segments"]
        limits[i] = (top["page_number"], top["end"]), tuple(run["end"])
    result = {}
    for win in rows:
        uid, n, a, b, anchor, checksum, fingerprint = win
        matched = [i for i, (start, end) in limits.items() if start <= (n,a) and (n,b) <= end]
        if not matched:
            continue
        ensure(len(matched) == 1 and uid and uid not in result and anchor and fingerprint, "window_collision")
        ref = book.evidence([(n,a,b)])
        ensure(ref["segments"][0]["content_hash"] == checksum, "passage_changed")
        result[uid] = dict(run=matched[0], ref=ref, window=win)
    return result


def _overlap(ref, window):
    _, n, a, b, *_ = window
    return sum(max(0, min(b,p["end"]) - max(a,p["start"]))
               for p in ref["segments"] if p["page_number"] == n)


def _unit(values):
    size = sqrt(sum(x*x for x in values))
    ensure(isfinite(size) and size > 0, "invalid_vector")
    return tuple(x/size for x in values)


def _seeds(thread):
    """A question and two claims using it are three possible readings, not three sources."""
    for i, row in enumerate(thread.rows):
        if row["literal_question"] or row["label"] == "问题":
            yield i, row["original"], None
        for note, role, pid in row["uses"]:
            if role == "supports":
                yield i, pid, note


def _forms(text, known):
    return {s for s, _, _ in look.forms(text, known)
            if look.literal.terms(s).keys() - look.literal.FILLER}


def _origins(book, thread, windows, check, counts):
    groups = defaultdict(list)
    for i, pid, note in _seeds(thread):
        check()
        counts.update(origins=1)
        row, ref = thread.rows[i], thread.proofs[pid]
        start = look.body_start(book, ref, thread.proofs[row["heading"]])
        text = "".join(book.verify(ref))
        if (start and note) or not text[start:].strip(" \n\t。；:："):
            counts.update(mixed_or_blank=1)
            continue
        matched = tuple(sorted((k, weight) for k, item in windows.items()
                        if item["run"] == row["run"] and (weight := _overlap(ref, item["window"]))))
        if not matched:
            counts.update(no_source_window=1)
            continue
        groups[matched].append((i, pid, note, text[start:]))
        counts.update(anchored=1)
    return groups


def _rank(keys, weights, unit, terms, checks):
    total = sum(w for _,w in weights)
    vector = _unit([sum(unit[k][i] * w / total for k,w in weights) for i in range(384)])
    lexical = Counter()
    for k,w in weights:
        lexical.update({word:value*w/total for word,value in terms[k].items()})
    size = sqrt(sum(t*t for t in lexical.values()))
    dense, sparse = {}, {}
    for j,k in enumerate(keys):
        if not j%64:
            checks()
        dense[k] = sum(a*b for a,b in zip(vector, unit[k], strict=True))
        norm = size * sqrt(sum(t*t for t in terms[k].values()))
        sparse[k] = sum(lexical[t]*n for t,n in terms[k].items()) / norm if norm else 0
    # Stable positional tie break. No lexical labels, drafts, or alerts in either score.
    return sorted(keys, key=dense.get, reverse=True), sorted(keys, key=sparse.get, reverse=True), dense


def _comparison(thread, windows, ranked, counts):
    """Printed repetitions are a diagnostic, never human relevance labels. No tuning here."""
    traces = []
    for path in thread.links():
        start = (path["source_index"],path["basis"],path["proposal"])
        target = thread.proofs[path["other"]]
        targets = {k for k,item in windows.items()
                   if item["run"] == thread.rows[path["target_index"]]["run"]
                   and _overlap(target,item["window"]) == sum(s["end"]-s["start"] for s in target["segments"])}
        counts.update(control=1)
        if start not in ranked or not targets:
            counts.update(unscorable=1, control_missing_source=int(start not in ranked),
                          control_missing_target=int(not targets))
            continue
        dense, sparse = ranked[start]
        ensure(targets <= set(dense), "target_outside_scope")
        ranks = [next(i for i,k in enumerate(order,1) if k in targets) for order in (dense,sparse)]
        counts.update(scorable=1, dense1=int(ranks[0]==1), lexical1=int(ranks[1]==1),
                      dense3=int(ranks[0]<=LIMIT), lexical3=int(ranks[1]<=LIMIT),
                      both3=int(max(ranks)<=LIMIT), candidate_count=len(dense))
        traces.append([path["id"], len(dense), len(targets), *ranks])
    return traces


def propose(book, thread, windows, vectors, model, lexicon, check):
    """Rank by source *window*, including printed questions which supplied no literal leads."""
    ensure(model and vectors.keys()==windows.keys(), "incomplete_vectors")
    unit, terms, words = {}, {}, {}
    known = {v["term"] for v in lexicon.entries.values()
             if v["kind"]!="work" and v["trust"] in ("verified","authoritative")}
    for k,item in windows.items():
        v = vectors[k]
        ensure(len(v)==384 and all(type(x) in (int,float) and isfinite(x) for x in v), "dimension")
        unit[k] = _unit(v)
        raw, = book.verify(item["ref"])
        terms[k] = look.literal.terms(raw)
        words[k] = _forms(raw, known)
    order = sorted(windows,key=lambda k:(windows[k]["window"][1:4], k))
    runs = thread.group["runs"]
    counts = Counter(windows=len(order), lines=len(thread.rows), sections=len(runs))
    groups = _origins(book,thread,windows,check,counts)
    ranked, suggestions = {}, []
    for weights,seeds in groups.items():
        check()
        r = thread.rows[seeds[0][0]]["run"]
        others = [k for k in order if windows[k]["run"] != r]
        if not others:
            counts.update(no_destination=len(seeds))
            continue
        dense,sparse,scores = _rank(others, weights, unit, terms, check)
        counts.update(rankings=1)
        for i,pid,note,text in seeds:
            identity = i,pid,note
            ensure(identity not in ranked, "duplicate_seed")
            ranked[identity] = dense,sparse
            forms = _forms(text, known)
            if not forms:
                counts.update(no_terms=1)
            for rank,k in enumerate(dense[:LIMIT],1):
                if round(scores[k],8) <= 0 or words[k] & forms:
                    continue
                suggestions.append([i,pid,note,[list(pair) for pair in weights],k,rank,round(scores[k],8)])
    traces = _comparison(thread, windows, ranked, counts)
    ensure(counts["origins"] == counts["anchored"]+counts["no_source_window"]+counts["mixed_or_blank"]
           and counts["control"] == len(thread.links()) == counts["scorable"]+counts["unscorable"], "lost_case")
    counts.update(candidates=len(suggestions), sources=len({x[0] for x in suggestions}),
                  targets=len({x[4] for x in suggestions}))
    return dict(version=VERSION, snapshot=book.snapshot, thread=thread.seal, lexicon=lexicon.fingerprint,
                model=model, vectors=digest([[k,digest(vectors[k])] for k in order]),
                windows=[windows[k]["window"] for k in order], leads=suggestions,
                comparison=traces, counts=dict(counts))


def replay(book, thread, atlas, report, lexicon, check, *, withdrawn=()):
    """Rebind private leads to actual page spans without keeping copies of text or vectors."""
    ensure(report["version"]==VERSION and report["thread"]==thread.seal and report["model"]
           and report["snapshot"]==book.snapshot and report["lexicon"]==lexicon.fingerprint,
           "different_source")
    windows = intervals(book,thread,atlas,report["windows"])
    ensure(len(windows)==len(report["windows"])==report["counts"]["windows"]
           and len(report["leads"])==report["counts"]["candidates"],"incomplete_report")
    off = set(withdrawn)
    ensure(not off.intersection(book.source.get(k) for k in ("edition","asset","work","rev","revision","scope"))
           and book.snapshot not in off and thread.group["id"] not in off, "withdrawn_chapter")
    proofs = dict(thread.proofs)
    notes = {n["about"]:n["id"] for n in thread.graph.collection(kind="wiki_block")}
    owners = defaultdict(list)
    for k,item in windows.items():
        ref = item["ref"]
        proofs[ref["id"]] = ref
        owners[k] = [j for j,row in enumerate(thread.rows) if row["run"]==item["run"] and
                     _overlap(proofs[row["original"]],item["window"])]
        if k in off or item["window"][4] in off:
            off.add(ref["id"])
    for ref in proofs.values():
        if any(s["page_id"] in off for s in ref["segments"]):
            off.add(ref["id"])
    seeds = {(i,pid,note):[list(pair) for pair in weights]
             for weights,rows in _origins(book,thread,windows,check,Counter()).items()
             for i,pid,note,_ in rows}
    nodes = list(thread.graph.nodes.values())
    for i,pid,note,weights,k,rank,score in report["leads"]:
        if len(nodes)%32==0:
            check()
        item = windows[k]
        source = thread.rows[i]
        ensure(seeds.get((i,pid,note))==weights and item["run"]!=source["run"] and owners[k]
               and type(rank) is int and 1<=rank<=LIMIT and 0<score<=1,"invalid_lead")
        parents = [source["id"], *[thread.rows[j]["id"] for j in owners[k]]]
        if note:
            parents.append(notes[note])
        refs = [pid, *[windows[x]["ref"]["id"] for x,_ in weights], item["ref"]["id"]]
        node = dict(protocol=VERSION, kind="passage_revisit", edition=book.source["edition"],
                    group=thread.group["id"], parents=parents, refs=list(dict.fromkeys(refs)),
                    source_index=i, basis=pid, proposal=note, target=item["ref"]["id"], lines=owners[k],
                    source_windows=[windows[x]["ref"]["id"] for x,_ in weights],
                    model=report["model"], rank=rank, similarity=score, meaning="unverified",
                    approval="unreviewed", state="machine_candidate", speaker_verified=False,
                    publication_eligible=False, retrieval_eligible=False)
        nodes.append(dict(node,id=digest(node)))
    return ResearchLinks(nodes,proofs.keys(),withdrawn=off),proofs

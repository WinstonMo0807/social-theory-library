"""Rebuild a local chapter notebook and reverse dependencies from original answers."""
from ..academic_links import ResearchLinks
from ..academic_notebook import Notebook
from ..academic_reading import digest, ensure
from . import chapter_notes as notes, clause_review

rv = notes.rv


def reread(book, plan, row, left, model, fetch, check):
    labels, drafts = {}, {}
    for i in range(left["first"], left["stop"]):
        check()
        key = rv.cr.request(book, plan, row, i, model)[0]
        pair = [fetch(rv.labels(book, plan, row, i, model, rev)[0]) for rev in (False,True)]
        labels[i] = rv.recheck(book, plan, row, i, model, fetch(key), pair)
        req = notes.request(book, plan, row, i, model)
        drafts[i] = notes.bind(book, plan, row, i, model, labels[i], fetch(req[0]))
    return labels, drafts


def assessments(book, plan, row, model, labels, drafts, fetch, check):
    result = {}
    for i, d in drafts.items():
        check()
        proposal = fetch(d["input"])
        req = clause_review.request(book, plan, row, i, model, proposal)
        result[i] = clause_review.bind(book, plan, row, i, model, labels[i], proposal, fetch(req[0]))
    return result


def build(book, plan, atlas, left, right, labels, drafts, relations=(), *, reviews=None):
    """Use only with reread output from a live volume. Keep citations and dependencies distinct."""
    indices = list(range(left["first"], left["stop"]))
    ensure(indices and list(labels)==list(drafts)==indices and atlas["snapshot"]==book.snapshot and
           atlas["plan"]==digest(plan) and not left["flags"] and not right["flags"] and
           left["kind"]==right["kind"]=="chapter" and left["parent"]==right["parent"] and
           left["stop"]==right["first"] and left in atlas["runs"] and right in atlas["runs"],
           "wrong_section")
    proofs, records, windows, slots = {}, [], {}, {}
    def verify(ref):
        book.verify(ref)
        proofs[ref["id"]] = ref
        return ref["id"]
    limits = [verify(r["title"]) for r in (left,right)]
    for i in indices:
        part = plan["parts"][i]
        rid = verify(book.evidence(part["ranges"]))
        ensure(part["proof"]==rid and part["group"]==left["group"], "window_changed")
        ids = []
        refs = notes.dn.dr.prepare(book, plan, i)[1]
        ensure(list(refs.values())==[v["ref"] for v in labels[i]], "coverage_gap")
        for v in labels[i]:
            source = verify(v["ref"])
            ensure(source not in slots, "duplicate_slot")
            node = digest([rv.VERSION,book.snapshot,v])
            slots[source] = node
            ids.append(node)
            records.append(dict(id=node, kind="sentence", state="machine_candidate",
                                refs=list(dict.fromkeys([source,rid])), parents=[], window=i))
        window = digest([rv.VERSION,rid,ids])
        windows[rid] = window
        records.append(dict(id=window, kind="reading", state="machine_draft",
                            refs=[rid], parents=ids, window=i))
    ensure(len(slots)==left["slots"], "incomplete_section")
    links = []
    for p in atlas["pointers"]:
        if p["target"] is None:
            continue
        seg, = p["source"]["segments"]
        n = seg["page_number"]
        if not tuple(left["start"]) <= (n,seg["start"]) < tuple(right["start"]):
            continue
        sources = []
        for ref_id, node in slots.items():
            s, = proofs[ref_id]["segments"]
            if s["page_number"]==n and s["start"]<=seg["start"] and s["end"]>=seg["end"]:
                sources.append(ref_id)
        if len(sources)!=1:
            continue
        refs = [sources[0],verify(p["source"]),verify(p["target"])]
        links.append(dict(id=p["id"], kind="chapter_pointer", state="machine_candidate", refs=refs,
                          parents=[slots[sources[0]]], marker=p["marker"]))
    records.extend(links)
    parents, units = {}, []
    for i, d in drafts.items():
        if "unit" not in d:
            continue
        unit = d["unit"]
        ensure(unit["input"]==d["input"] and unit["approval"]=="unreviewed" and
               not unit["retrieval_eligible"] and not unit["publication_eligible"], "invalid_candidate")
        cited = {verify(e["ref"]) for e in unit["evidence"]}
        local = {v["ref"]["id"] for v in labels[i]}
        ensure(cited and cited<=local, "borrowed_source")
        context = {verify(v) for v in d["contexts"]}
        ensure(local<=context and context-local<=windows.keys(), "lost_context")
        dependencies = {plan["parts"][i]["proof"]} | (context-local)
        parents[unit["id"]] = sorted(windows[rid] for rid in dependencies)
        units.append(unit)
    notebook = Notebook([*units,*relations], {book.source["edition"]:book})
    ensure(not notebook.graph.collection(kind="reading_lead") and
           set(parents)<=notebook.graph.nodes.keys() and
           len(notebook.graph.collection(kind="relation"))==len(relations), "unexpected_projection")
    for k,v in notebook.graph.nodes.items():
        records.append(dict(v,parents=parents[k]) if k in parents else v)
    review_ids = []
    if reviews is not None:
        ensure(list(reviews)==indices, "partial_review")
        for i,r in reviews.items():
            d = drafts[i]
            rid = plan["parts"][i]["proof"]
            refs = [rid]
            deps = [windows[rid]]
            if "unit" in d:
                deps.append(d["unit"]["id"])
            for context in d["contexts"]:
                parent = windows.get(context["id"])
                if parent and parent not in deps:
                    deps.append(parent)
            for e in r.get("selected",[]):
                ensure(e["parent"] in [v["ref"] for v in labels[i]], "foreign_clause")
                s, = e["parent"]["segments"]
                t, = e["ref"]["segments"]
                ensure(s["page_id"]==t["page_id"] and s["start"]<=t["start"]<t["end"]<=s["end"],
                       "outside_clause")
                refs.append(verify(e["ref"]))
            identity = digest([i, r, refs, deps])
            records.append(dict(id=identity, kind="clause_check", window=i, state="machine_draft",
                                parents=deps, refs=list(dict.fromkeys(refs))))
            review_ids.append(identity)
    summary = dict(kind="chapter_review", state="machine_draft", refs=limits,
                   parents=[*windows.values(), *notebook.notes.values(), *[p["id"] for p in links], *review_ids],
                   gaps=left["gaps"], approval="unreviewed")
    records.append(dict(summary, id=digest(summary)))
    graph = ResearchLinks(records,proofs)
    ensure(len(graph.nodes)==len(records), "missing_dependencies")
    return graph,proofs

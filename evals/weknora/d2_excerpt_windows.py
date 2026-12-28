"""Read-only join of reviewed-location drafts and current search anchors. No semantic inference."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import time_ns

from d2_ordered_units import (BASE, MODEL, SHELF, STATUS, desk, fetch, key, safe, guarded, shelf,
                              valid, volume, program, linked_reading, inventory, summary, independent, sha)
from d2_outline_questions import FOLDER, locked, freeze


def current_windows(book, item, proofs, access, check):
    """Query by all page segments, including continuations not starting on a selected page."""
    from django.db.models import Q
    from catalog.models import EvidenceSegment, KnowledgeLegacyMapping
    from matched_shelf import verified
    from readonly import g
    from research_tasks import documents
    pages = {s["page_number"] for p in proofs for s in p["segments"]}
    anchors = EvidenceSegment.objects.filter(page__document_revision_id=item["rev"],
        page__page_number__in=pages, anchor__document_revision_id=item["rev"]).values("anchor_id")
    links = KnowledgeLegacyMapping.objects.filter(target_id__in=anchors, target_type="anchor",
                                                  quality="verified_text")
    direct = links.filter(source_type="discovery_document").values("source_id")
    spans = [str(i) for i in links.filter(source_type="evidence_span").values_list("source_id", flat=True)]
    check()
    query = documents(g, item).filter(vector_ready=True).filter(
        Q(pk__in=direct) | Q(payload__evidence_span_id__in=spans))
    ids = sorted(str(uid) for uid in query.values_list("pk", flat=True))
    refs = verified(g, ids, access, {item["edition"]:item}, check)
    valid(set(ids) == refs.keys() and book.source["edition"] == item["edition"], "lost_anchor")
    return refs


def intersect(store, check, pin, refs, proofs):
    """Measure existing exposure only. Read neither questions nor target positions."""
    from readonly import g
    from catalog.services.discovery_projection import verify_generation_index
    from d2_outline_matrix import fingerprint
    desk.verify_directory(FOLDER)
    results = locked(FOLDER/"results.json", pin)
    seal = locked(FOLDER/"seal-v2.json", results["seal"])
    valid(str(g.pk) == seal["generation"] and verify_generation_index(g) == seal["index"] and
          fingerprint(check) == seal["code"] and len(results["entries"]) == 24, "different_index")
    stats = Counter()
    for q, (handle, expected) in results["entries"].items():
        check()
        row = store.get(handle)
        valid(key(row) == expected and row["query"] == q and row["seal"] == results["seal"], "changed_result")
        sets = dict(raw=row["ids"]["patched"]+row["ids"]["dense"], pool=row["ids"]["W_pool"],
                    top=row["arms"]["C"])
        for stage, ids in sets.items():
            shared = set(ids) & refs.keys()
            valid(all(refs[k] == row["refs"][k] for k in shared), "different_anchor")
            hits = sum(bool(shared.intersection(r["whole"])) for r in proofs.values())
            stats[stage+"_questions"] += int(bool(hits))
            stats[stage+"_excerpt_pairs"] += hits
    return dict(stats)


def run(check, store, args):
    from readonly import g
    from catalog.services.retrieval import ordered_compilation as oc, excerpt_windows as ew
    from catalog.services.discovery_projection import verify_generation_index
    receipt = fetch(store, args.units)
    valid(receipt["state"] == "review_only" and receipt["shelf"] == SHELF
          and receipt["model"] == MODEL and receipt["code"] == program(oc)
          and desk.last(BASE/STATUS)["checkpoint"] == args.units, "stale")
    linked = linked_reading(oc, store, receipt, check)
    source, snapshot, _ = linked
    items, access, current = shelf(check)
    index = verify_generation_index(g)
    generation = str(g.pk)
    counts, editions, all_refs, excerpts = Counter(), {}, {}, {}

    def load(handle, signature):
        data = store.get(handle)
        valid(data is not None and key(data) == signature, "changed_answer")
        return data

    for i, item in enumerate(items, 1):
        ed = item["edition"]
        if ed not in receipt["books"]:
            continue
        current()
        book, plan = volume(item, access, store, check, current)
        queue, atlas, ledger = inventory(oc, store, source, snapshot, item)
        entry = receipt["books"][ed]
        records, view = oc.replay(book, plan, atlas, queue, ledger, entry, load, check)
        valid(summary(records, view) == entry["counts"] and
              all(entry[k] == v for k, v in independent(view, records).items()), "changed_binding")
        drafts = {}
        proofs = {}
        for record in records:
            for e in record["entries"]:
                u = e["unit"]
                valid(u["id"] not in drafts and not any(u[k] for k in
                      ("speaker_verified", "retrieval_eligible", "publication_eligible")), "promotion")
                drafts[u["id"]] = [[t["role"], t["ref"]["id"]] for t in e["selected"]]
                for p in e["selected"]:
                    book.verify(p["ref"])
                    proofs[p["ref"]["id"]] = p["ref"]
        refs = current_windows(book, item, proofs.values(), access, check)
        data = ew.resolve(book, proofs.values(), refs, generation=generation)
        valid(data.keys() == proofs.keys() and not (data.keys() & excerpts.keys())
              and not (refs.keys() & all_refs.keys()), "duplicate")
        tally = Counter(x["state"] for x in data.values())
        tally.update(books=1, drafts=len(drafts), refs=len(refs), excerpts=len(proofs),
                     uses=sum(map(len, drafts.values())),
                     cross_page=sum(len(r["segments"]) > 1 for r in proofs.values()))
        for links in drafts.values():
            valid(bool(links), "missing_proof")
            tally["all_whole"] += int(all(data[k]["whole"] for _, k in links))
            tally["all_covered"] += int(all(data[k]["state"] in ("single", "combined") for _, k in links))
        for uid, row in data.items():
            check()
            removed = ew.resolve(book, [proofs[uid]], refs, generation=generation, withdrawn=row["dependencies"])
            valid(removed[uid]["state"] == "absent", "still_present")
            tally["withdrawals"] += 1
        valid(not ew.resolve(book, proofs.values(), refs, generation=generation, withdrawn=[item["revision"]])
              and ew.resolve(book, proofs.values(), refs, generation=generation) == data, "restore")
        counts.update(tally)
        editions[ed] = dict(links=drafts, locators=data, counts=dict(tally))
        all_refs.update(refs)
        excerpts.update(data)
        print("source", i, dict(tally), flush=True)
    exposure = intersect(store, check, args.results, all_refs, excerpts)
    current()
    valid(verify_generation_index(g) == index and desk.last(BASE/STATUS)["checkpoint"] == args.units
          and linked_reading(oc, store, receipt, check) == linked and
          counts["books"] == len(receipt["books"]) and counts["drafts"] == receipt["counts"]["proposals"]
          and counts["uses"] == sum(v for k,v in receipt["counts"].items() if k.startswith("use_")), "changed")
    data = dict(state="locations_only", code=[sha(Path(p)) for p in (__file__, ew.__file__)],
                generation=generation, index=index, units=args.units, results=args.results,
                counts=dict(counts), editions=editions, exposure=exposure)
    path = BASE/("excerpt-windows-"+str(time_ns())+".json")
    print(path.name, freeze(path, data), dict(counts), exposure, flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("units")
    parser.add_argument("results")
    args = parser.parse_args()
    safe(lambda: guarded("excerpt-windows", lambda check, store: run(check, store, args)))

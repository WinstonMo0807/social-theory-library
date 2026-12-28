"""Replay a separate request against C, preserving every primary hit. No new ranking, labels or model."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from d2_four import summary
from scholar import current_routes, edition_grade as panel, edition_trial as trial
from scholar.edition_trial import session, key, sha, valid


def inspect(guide, graph, hits, primary, reply, words):
    """Rebuild every evidence list from the book, independent of the response."""
    from catalog.services.retrieval.parallel_reading import included
    from catalog.services.academic_wiki import page_link

    seeds, originals = reply["suggested"], reply["originals"]
    valid(reply["mode"]=="additional_reading" and not reply["publication"]
          and reply["academic_acceptance"] is None and len(set(seeds))==len(seeds)<=8,
          "invalid_supplement")
    previous = {r["unit"] for r in primary["units"]}
    units = {row["unit"] for row in reply["units"]}
    valid(len(units)==len(reply["units"]) and not previous & units, "repeated_draft")
    positions = set()
    for row in reply["units"]:
        uid = row["unit"]
        link = graph.links[uid]
        valid(row["version"]==guide.readings.pages[uid].version and row["state"]=="machine_draft"
              and (row["needs_scope"],row["revisit"])==(link.needs_scope,link.needs_context)
              and tuple((x["excerpt"], x["role"]) for x in row["evidence"])==link.evidence
              and any(p in seeds for p,_ in link.evidence), "changed_unit")
        for pid,role in link.evidence:
            valid(any(not t["edge"] and t["unit"]==uid for t in guide.paths[pid]),"comparison_as_support")
            positions.add(pid)
    valid(set(seeds)<=positions==originals.keys()==reply["pages"].keys(),"unbound_excerpts")
    for pid,ref in originals.items():
        valid(pid==ref["id"] and guide.positions[pid]["proof"]==ref and
              reply["pages"][pid]==page_link(ref),"wrong_page")
    for pid in seeds:
        valid(len(words.intersection(guide.positions[pid]["words"]))>=2 and
              not any(included(originals[pid],loc) for loc in hits.values()), "not_new")
    return Counter(questions=1, requested=int(bool(seeds)), seeds=len(seeds), drafts=len(units),
                   excerpts=len(positions), related=len(positions-set(seeds)),
                   cross_page=sum(len({s["page_number"] for s in ref["segments"]})>1 for ref in originals.values()),
                   **Counter(x["role"] for r in reply["units"] for x in r["evidence"] if x["excerpt"] not in seeds))


def run(check, store, after, receipt):
    from catalog.services.academic_reading import authorized_volume
    from catalog.services.research import result_readings as api
    from catalog.services.retrieval import excerpt_readback, parallel_reading, route_search, route_documents
    from scholar import exit_coverage as cv

    def code():
        return [sha(Path(m.__file__)) for m in (panel,current_routes,api,cv,excerpt_readback,
                parallel_reading,route_search,route_documents)] + [sha(Path(__file__))]

    before = code()
    prior = store.get(receipt)
    valid(key(prior)==receipt and prior["exposure"]==panel.EXPOSURE and prior["source"]["source"]==after
          and not prior["publication"], "wrong_replay")
    _,_,pool,records,_,base,_,items,access,live,watch,budget = panel.reopen(check,store)
    g,admin,books,permissions,view,current,identity,_,_,graph = current_routes.prepare(
        check,store,after,with_graph=True)
    valid(items==books and permissions==access and prior["source"]==identity and prior["base"]==base,
          "different_scope")
    engine = api.ResultReadings(admin,g,view,graph,watch)
    total,by_question,elapsed,reading = Counter(),{},[],defaultdict(set)
    for i,(qid,r) in enumerate(records.items(),1):
        watch()
        target = prior["details"][qid]
        ranking = tuple(r["arms"]["C"])
        hits = {doc:r["refs"][doc] for doc in ranking}
        baseline = key(hits)
        primary = engine.resolve(hits)
        valid(key(primary)==target["responses"]["C"] and key(r["arms"])==target["ranks"], "changed_base")
        query = pool["questions"][qid]
        start = monotonic()
        extra = engine.companion(hits,query)
        elapsed.append(round(1000*(monotonic()-start),2))
        valid(key(hits)==baseline and tuple(hits)==ranking and key(r["arms"])==target["ranks"], "displaced")
        counts = inspect(view, graph, hits, primary, extra, route_search.tokens(query))
        added = extra["originals"]
        for pid, ref in added.items():
            reading[ref["edition"]].add(pid)
        raw = cv.intervals(hits.values())
        deep = cv.intervals(r["refs"][d] for d in r["arms"]["D2"])
        old = cv.intervals(primary["originals"].values(),proofs=True)
        new = cv.intervals(added.values(),proofs=True)
        unique = cv.subtract(cv.subtract(new,raw),old)
        more = cv.subtract(deep,raw)
        counts.update(unchanged=len(hits),new_points=cv.length(unique),gains=int(bool(unique)),
                      outside_both=cv.length(cv.subtract(unique,deep)),
                      deep_overlap=cv.length(unique)-cv.length(cv.subtract(unique,deep)),
                      prior_points=cv.length(more))
        valid(counts["prior_points"]==target["source_coverage"]["C_to_D2"]["added_points"],"moved_ranges")
        total.update(counts)
        by_question[qid] = dict(order=baseline,reply=key(extra),counts=dict(counts))
        if i%4==0:
            live()
            current()
            budget.measure(i,"companion")
            print("confirmed",i,flush=True)

    # Verify the exact bytes against the volume, not a reconstruction of snippets.
    actual = Counter()
    for item in items:
        ed = item["edition"]
        if not reading.get(ed):
            continue
        current()
        book = authorized_volume(item, access, watch, raw_only=True)
        wanted = reading[ed]
        proofs = [view.positions[pid]["proof"] for pid in sorted(wanted)]
        windows = {d:view.documents[d] for pid in wanted for d in view.positions[pid]["windows"]}
        opened = excerpt_readback.from_windows(book,proofs,windows,generation=view.generation)
        valid(opened.keys()==wanted, "unread_excerpts")
        for proof in proofs:
            watch()
            hit = opened[proof["id"]]
            valid(list(hit["segments"])==book.verify(proof), "changed_text")
            actual.update(excerpts=1,segments=len(hit["segments"]),codepoints=sum(map(len,hit["segments"])))
        del book
        actual["editions"] += 1
    live()
    current()
    valid(len(by_question)==48 and actual["excerpts"]==sum(map(len,reading.values()))
          and before==code() and current_routes.fingerprint(view)==identity["routes"], "incomplete")
    report = dict(code=before, prior=receipt, source=identity, counts=dict(total), actual=dict(actual),
                  details=by_question, publication=False, academic_acceptance=None, models=0, reranks=0)
    stamp = key(report)
    store.put(stamp, report)
    valid(store.get(stamp)==report,"lost_report")
    print("companion",stamp,dict(total),dict(actual))
    print("optional_ms",summary(elapsed))


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--receipt",required=True)
    args = cli.parse_args()
    with patch.object(session,"Probe",trial.StrictProbe):
        session.safe(lambda:session.protected("companion-reading",False,
                     lambda check,store:run(check,store,args.after,args.receipt)))

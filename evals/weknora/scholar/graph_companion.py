"""Post-seal coverage only. Keep D's original ranking. No model, votes or new questions."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from scholar import theory_receipts as receipt, theory_replication as replica
from scholar.edition_trial import key, session, sha, valid


def account(d, c, d2, attached, optional):
    """Subtract interval unions per question. Never infer a recovered answer or join fragments."""
    from scholar.exit_coverage import subtract, length
    extra = subtract(subtract(optional, d), attached)
    outside = subtract(subtract(extra, c), d2)
    lost_c = subtract(c, d)
    lost_d2 = subtract(d2, d)
    additions = length(extra)
    counts = Counter(extra=additions, outside=length(outside),
                     gained_questions=int(bool(additions)), novel_questions=int(bool(outside)))
    for tag, lost in (("C", lost_c), ("D2", lost_d2)):
        remaining = subtract(lost, attached)
        overlap = length(remaining) - length(subtract(remaining, extra))
        valid(0 <= overlap <= min(additions, length(remaining)), "invalid_overlap")
        counts[tag + "_missing"] = length(lost)
        counts[tag + "_attached"] = length(lost) - length(remaining)
        counts[tag + "_optional"] = overlap
        counts[tag + "_touched"] = int(overlap > 0)
    valid(counts["outside"] <= additions, "invalid_union")
    return counts


def audit(check, store, args):
    from catalog.services.discovery_projection import verify_generation_index
    from catalog.services.research.result_readings import ResultReadings
    from catalog.services.retrieval.route_search import tokens
    from django.db import connection
    from matched_shelf import verified
    from readonly import g
    from resource_cycle import inactive
    from scholar import exit_coverage as cv

    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0] == "on" and inactive(), "not_idle_or_readonly")
    paired = replica.paired
    plan, batches, expected, envelopes = paired.paired(check, receipt.PLAN, receipt.BINDING, receipt.COMPANION)
    with patch.multiple(replica.paired_review, PLAN=receipt.PLAN, BINDING=receipt.BINDING,
                        COMPANION=receipt.COMPANION):
        prior = replica.paired_review.read_comparison(args.exposure, args.comparison)
    program = sha(Path(__file__))
    index = verify_generation_index(g)
    entries = paired.review.complete(plan, receipt.PLAN, receipt.BINDING, batches, prior["results"], index)
    generation, admin, items, access, view, current, identity, _, _, graph = paired.current_routes.prepare(
        check, store, plan["source"], with_graph=True)
    valid(generation == g and key(identity) == plan["identity"], "changed_projection")
    allowed = {i["edition"]: i for i in items}
    engine = ResultReadings(admin, g, view, graph, check)
    queries = batches[0] | batches[1]
    summary, timings, evidence = Counter(), [], {}
    for qid, (handle, signature, seal) in entries.items():
        check()
        row = store.get(handle)
        valid(key(row) == signature and row["seal"] == seal and row["query"] == qid, "changed_result")
        arms, _ = paired.review.stages(row, expected[qid])
        ids = list(dict.fromkeys(d for a in ("C", "D", "D2") for d in arms[a]))
        refs = verified(g, ids, access, allowed, check)
        valid(set(ids) == refs.keys() and all(refs[d] == row["refs"][d] for d in ids), "changed_reference")
        q = queries[qid]
        full = paired.qualify_question(view, graph, engine, q, expected[qid])
        valid(key(full) == envelopes[qid], "changed_envelope")
        head = list(arms["D"])
        hits = {d: refs[d] for d in head}
        digest = key([head, hits])
        attached = engine.resolve(hits)
        start = monotonic()
        reply = engine.companion(hits, q)
        timings.append(round((monotonic() - start)*1000, 2))
        valid(list(hits) == head == arms["D"] and key([head, hits]) == digest, "displaced")
        counts = paired.companion_reading.inspect(view, graph, hits, attached, reply, tokens(q))
        paired.check_subset(full, reply, attached, hits)

        def area(name):
            return cv.intervals(refs[d] for d in arms[name])

        counts.update(account(area("D"), area("C"), area("D2"),
                              cv.intervals(attached["originals"].values(), proofs=True),
                              cv.intervals(reply["originals"].values(), proofs=True)))
        counts.update(unchanged=len(head))
        summary.update(counts)
        evidence[qid] = key([digest, attached, reply, counts])
        if len(evidence) % 4 == 0:
            current()
            valid(verify_generation_index(g) == index and inactive(), "changed_or_busy")
            print("checked", len(evidence), flush=True)
    current()
    valid(len(evidence) == 48 and summary["unchanged"] == 960 and program == sha(Path(__file__))
          and plan["code"] == replica.pin(check)
          and paired.current_routes.fingerprint(view) == identity["routes"], "incomplete")
    result = dict(protocol="post-seal-originals-1", code=program, plan=receipt.PLAN,
                  exposure=args.exposure, comparison=args.comparison, proofs=evidence,
                  counts=dict(summary), primary="D", publication=False, extra_model_calls=0,
                  academic_scores=None)
    digest = key(result)
    store.put(digest, result)
    valid(store.get(digest) == result, "missing_receipt")
    current()
    print("additional", digest, dict(summary), paired.review.summary(timings), flush=True)


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("exposure")
    cli.add_argument("comparison")
    args = cli.parse_args()
    with replica.study():
        session.safe(lambda: session.protected("post-seal-D", False, lambda c, s: audit(c, s, args)))

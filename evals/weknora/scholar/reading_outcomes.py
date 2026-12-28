"""Verify human-only reading decisions independently from primary ranking scores."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path
from unittest.mock import patch

from d2_assess import FIELDS
from d2_route_panel import votes_for
from scholar import paired_review as review
from scholar.edition_trial import desk, key, locked, session, sha, valid, StrictProbe

ROLES = ("direct","counter","qualifies","context","unrelated")


def judge(cards, groups, votes):
    """Missing quotes, unreviewed questions and partial overlaps must not inflate usefulness."""
    needed = {q for q,c in cards.items() if c["candidates"]}
    valid(needed==votes.keys() and needed,"incomplete_reading")
    result = {}
    for q in sorted(needed):
        card,decision = cards[q],votes[q]
        valid(set(decision)=={"question","assessment","source","adjudicated","candidates"}
              and decision["question"]==q and decision["assessment"]==card["assessment"]
              and decision["source"]=="human" and decision["adjudicated"] is True,"not_adjudicated")
        entries = decision["candidates"]
        by_id = {r["id"]:r for r in entries}
        valid(len(entries)==len(by_id)==len(card["candidates"]) and
              set(by_id)=={c["id"] for c in card["candidates"]},"wrong_candidates")
        roles = defaultdict(Counter)
        seconds = 0
        for uid,vote in by_id.items():
            valid(set(vote)=={"id","role","seconds",*FIELDS} and vote["role"] in ROLES and
                  type(vote["seconds"]) in (int,float) and isfinite(vote["seconds"])
                  and 0<vote["seconds"]<86400 and all(type(vote[k]) is bool for k in FIELDS)
                  and (vote["role"]!="direct" or all(vote[k] for k in FIELDS)), "invalid_vote")
            group = groups[uid]
            path = "attached" if group["attached"] else "seed" if group["seed"] else "associated"
            valid(group["attached"] or group["optional"],"unbound_origin")
            # Evidence can be partly redundant. Never attribute a judgment on the whole
            # quote to its unseen fragment. Unverified context is not a confirmed finding.
            role = vote["role"] if all(vote[k] for k in FIELDS) else "unchecked"
            roles[path][role]+=1
            if group["optional"] and not group["attached"]:
                roles["additional_"+group["added"]][role]+=1
            seconds += vote["seconds"]
        result[q] = dict(seconds=seconds,roles={k:dict(r) for k,r in roles.items()})
    return result


def summary(questions, rows):
    subset = [rows[q] for q in sorted(questions) if q in rows]
    counts,found = defaultdict(Counter),defaultdict(Counter)
    for result in subset:
        for category,roles in result["roles"].items():
            counts[category].update(roles)
            found[category].update(roles.keys())
    return dict(questions=len(questions),with_excerpts=len(subset),no_excerpts=len(questions)-len(subset),
                excerpts={k:dict(c) for k,c in counts.items()},questions_by_role={k:dict(c) for k,c in found.items()},
                review_seconds=sum(r["seconds"] for r in subset))


def source_folder(record):
    if record["pilot"]:
        valid(record["origin"]==review.PILOT and record["exposure"]==review.panel.EXPOSURE,"foreign_pilot")
        return review.study.PREVIOUS
    # The shared attestation reader otherwise defaults to the second study's bindings.
    with review.study.study():
        review.read_comparison(record["exposure"],record["origin"])
    return review.study.ROOT


def inspect(check,store,handle,judgments):
    from catalog.services.academic_reading import authorized_volume
    from d2_work import shelf
    record = store.get(handle)
    valid(key(record)==handle and record["policy"]==review.POLICY and record["academic_scores"] is None
          and record["publication"] is False and type(record["pilot"]) is bool,"wrong_receipt")
    origin = record["origin"]
    root = source_folder(record)
    desk.verify_directory(root)
    exposure = locked(root/"exposure.json",record["exposure"])
    plan = locked(root/"plan.json",exposure["plan"])
    main = locked(root/"review.json",exposure["review"])
    packet = locked(root/("reading-"+origin+".json"),record["packet"])
    cards = {r["question"]:r for r in packet["items"]}
    ids = [c["id"] for card in cards.values() for c in card["candidates"]]
    valid(len(cards)==len(packet["items"])==len(main["questions"])==48 and
          main["questions"]==packet["prompts"] and cards.keys()==main["questions"].keys()
          and len(ids)==len(set(ids))==record["counts"]["candidates"] and
          set(ids)==record["groups"].keys(),"mixed_panels")
    watch,budget = review.study.review.limited(store,check)
    items,access,current = shelf(watch)
    valid(len(items)==58 and {b["edition"]:b["revision"] for b in items}==packet["scope"],"changed_scope")
    books = defaultdict(dict)
    for card in cards.values():
        for c in card["candidates"]:
            ref=c["page_source"]
            valid(review.pages(ref)==c["segments"] and c["role"] is c["source"] is None and
                  c["adjudicated"] is False and all(c[k]==ref[k] for k in ("edition","asset")) and
                  (c["revision"],c["source_revision"])==(ref["rev"],ref["revision"])
                  and books[ref["edition"]].setdefault(ref["id"],ref)==ref,"changed_quote")
    valid(books.keys()<=packet["scope"].keys(),"foreign_source")
    seen = Counter()
    for item in items:
        if item["edition"] not in books:
            continue
        current()
        book = authorized_volume(item,access,watch,raw_only=True)
        for ref in books[item["edition"]].values():
            watch()
            pieces=book.verify(ref)
            seen.update(distinct=1,segments=len(pieces),characters=sum(map(len,pieces)))
        del book
        budget.measure(seen["distinct"],"originals")
    valid(all(seen[k]==record["counts"].get(k,0) for k in ("distinct","segments","characters")),
          "changed_counts")
    current()
    report = dict(panel=handle,packet=record["packet"],judgments=judgments,code=sha(Path(__file__)),
                  actual=dict(seen),primary_scores=None,reading_outcomes=None,publication=False)
    if judgments is not None:
        votes = votes_for(root,judgments,record["packet"],cards)
        rows = judge(cards,record["groups"],votes)
        labels = locked(root/"hypotheses.json",plan["labels"])
        original = {q for q,r in labels.items() if r["parent"] is None}
        valid(labels.keys()==cards.keys() and len(original)==40,"different_questions")
        report["reading_outcomes"] = dict(base=summary(original,rows),
                                          variants=summary(cards.keys()-original,rows),rows=rows)
    current()
    digest=key(report)
    store.put(digest,report)
    valid(store.get(digest)==report,"missing_outcomes")
    print("reading-review",digest,dict(seen),"judgments",judgments is not None,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("receipt")
    cli.add_argument("--judgments")
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("reading-outcomes",False,
                     lambda check,store:inspect(check,store,args.receipt,args.judgments)))

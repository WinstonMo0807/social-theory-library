"""Post-seal title exposure of optional readings. Never grade excerpts or alter rankings."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from scholar import paired_review as review, panel_witness as witness, reading_outcomes
from scholar.edition_trial import key, locked, session, sha, valid


def classify(wanted, ranked_editions, excerpts, works):
    """Count each optional-only selection once per question. Keep distinct works separate."""
    known = set(works.values())
    valid(wanted <= known and ranked_editions <= works.keys(), "foreign_work")
    ranked = {works[ed] for ed in ranked_editions}
    offered, seen = set(), set()
    sums = Counter(questions=1, targets=len(wanted), missing=len(wanted-ranked))
    for rid, ed, route in excerpts:
        valid(rid not in seen and ed in works and
              all(type(route[k]) is bool for k in ("seed","optional","attached")) and
              (route["optional"] or route["attached"]) and (not route["seed"] or route["optional"])
              and route["added"] in {"whole","part","none"}, "invalid_origin")
        seen.add(rid)
        if route["attached"]:
            sums["shared" if route["optional"] else "attached_only"] += 1
            continue
        work = works[ed]
        offered.add(work)
        group = "control" if not wanted else "target" if work in wanted else "other"
        sums["excerpts"] += 1
        sums[group] += 1
        sums[group + ("_seed" if route["seed"] else "_linked")] += 1
        sums[group + "_" + route["added"]] += 1
        sums["same_edition" if ed in ranked_editions else
             "another_edition" if work in ranked else "outside_top_works"] += 1
    kind = ("empty" if not offered else "unlabelled" if not wanted else
            "other_only" if not offered & wanted else "target_only" if offered <= wanted else "mixed")
    sums[kind] += 1
    sums.update(missing_also_in_supplement=len((wanted-ranked) & offered),
                added_work_pairs=len(offered-ranked))
    return sums


def aggregate(cards, groups, labels, records, works, second, depth):
    valid(cards.keys()==records.keys()==labels.keys() and second<=set(works.values()), "wrong_scope")
    result, seen = defaultdict(Counter), set()
    for q, card in cards.items():
        label = labels[q]
        wanted = set(label["catalogue_hypotheses"])
        valid(len(wanted)==len(label["catalogue_hypotheses"]) and
              (label["category"]=="缺证核查")== (not wanted), "wrong_control")
        variant = label["parent"] is not None
        if variant:
            parent = labels[label["parent"]]
            valid(wanted and parent["parent"] is None and
                  set(parent["catalogue_hypotheses"])==wanted, "wrong_variant")
        layer = ("all_started" if wanted<=second else "some_started" if wanted & second else "none_started")
        row = records[q]
        ranked = {row["refs"][d]["edition"] for d in row["arms"]["C"]}
        refs = []
        for item in card["candidates"]:
            uid, ref = item["id"], item["page_source"]
            valid(uid not in seen and uid in groups and uid==key([card["assessment"],ref["id"]])
                  and item["edition"]==ref["edition"], "changed_selection")
            seen.add(uid)
            refs.append((ref["id"],ref["edition"],groups[uid]))
        counts = classify(wanted,ranked,refs,works)
        form = "variants" if variant else "base" if wanted else "controls"
        if wanted:
            prior = depth["traces"][q]
            valid((prior["tier"],prior["form"],prior["work_count"],prior["missing"])==
                  (layer,form,len(wanted),counts["missing"]), "changed_exposure")
        if form=="base":
            result[layer].update(counts)
        result[form].update(counts)
        result["all"].update(counts)
    valid(seen==groups.keys() and depth["traces"].keys()==
          {q for q,t in labels.items() if t["catalogue_hypotheses"]}, "partial_pool")
    return {name:dict(counter) for name,counter in result.items()}


def run(check, store, handle):
    import scan_page_desk as ui

    def fetch(stamp):
        data = store.get(stamp)
        valid(key(data)==stamp, "changed_receipt")
        return data

    def code():
        return [sha(Path(f)) for f in (__file__,witness.__file__,reading_outcomes.__file__,ui.__file__)]

    before = code()
    report = fetch(handle)
    prior = fetch(report["review"])
    record = fetch(prior["panel"])
    valid(report["program"][:3]==before[1:] and report["originals"]==prior["actual"]
          and report["publication"] is prior["publication"] is record["publication"] is False
          and report["academic_scores"] is prior["judgments"] is record["academic_scores"] is None
          and record["pilot"] is False and record["policy"]==review.POLICY
          and prior["packet"]==record["packet"] and prior["code"]==before[2]
          and record["code"]==[sha(Path(m.__file__)) for m in (review,review.panel,review.study)],
          "wrong_witness")
    root = reading_outcomes.source_folder(record)
    packet = locked(root/("reading-"+record["origin"]+".json"),record["packet"])
    with review.study.study(), patch.multiple(review.panel,ROOT=root,EXPOSURE=record["exposure"]):
        opened = review.panel.reopen(check,store)
    exposure,plan,pool,records,_,_,_,items,access,live,watch,_ = opened
    books,allowed,_,_,preview,edits,off,fresh = witness.sources(watch)
    heads = ui.heads()
    branch, compilation = ui.compilation(ui.latest())
    work = ui.current_worklist(branch,heads)
    valid(books==items and allowed==access and work and key(work)==report["worklist"]
          and compilation["origin"]["preview"]==preview and compilation["origin"]["edits"]==key(edits)
          and {i["edition"]:i["revision"] for i in items}==packet["scope"]
          and packet["prompts"]==pool["questions"],"stale_witness")
    cards = {c["question"]:c for c in packet["items"]}
    valid(len(cards)==len(packet["items"])==48 and not any(
        c["page_source"]["id"] in off for card in cards.values() for c in card["candidates"]),
        "changed_packet")
    def current():
        watch()
        fresh()
        live()
        valid(heads==ui.heads() and branch==ui.compilation(ui.latest())[0] and before==code(),
              "moved_heads")

    current()
    labels = locked(root/"hypotheses.json",plan["labels"])
    second = review.study.review.reading_depth(store,plan,items)
    works = {i["edition"]:i["work"] for i in items}
    counts = aggregate(cards,record["groups"],labels,records,works,second,exposure["depth"])
    total = counts["all"]
    valid(len(second)==exposure["depth"]["started_works"]
          and total["excerpts"]+total.get("shared",0)==record["counts"]["optional"]
          and total.get("shared",0)==record["counts"]["shared"]
          and total["excerpts"]+total.get("attached_only",0)+total.get("shared",0)==len(record["groups"])
          and [counts[f]["questions"] for f in ("base","variants","controls")]==[38,8,2],
          "incomplete_totals")
    result = dict(witness=handle,program=before,source=plan["source"],counts=counts,
                  model_calls=0,academic_scores=None,publication=False)
    stamp = key(result)
    current()
    store.put(stamp,result)
    valid(fetch(stamp)==result,"missing_report")
    current()
    print("companion-scope",stamp,total["excerpts"],flush=True)


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("witness")
    args = parser.parse_args()
    session.safe(lambda:session.protected("companion-scope",False,lambda c,s:run(c,s,args.witness)))

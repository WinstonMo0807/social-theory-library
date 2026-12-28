"""Rebind selected packets on the current 58-edition branch. Never include drafts in model inputs."""
from collections import Counter
from d2_discourse_plan import valid,key
from d2_ordered_units import BASE,MODEL,desk
from d2_ordered_wiki import sources

# The two pre-existing samples are immutable and must never be expanded by a later run.
PREVIOUS = "62904b43787818bc5cf32edaa7b782d347bf4ec01618c72e085f64426c8cfdf2"
CLAIMS = "4f5ec89542d9b220200446c1b78495dfa285086e6b1649f661040ceb18d5c0c1"


def select(records,failed,added):
    fixed,remaining = {},[]
    for r in records:
        if not r["entries"]:
            continue
        rid = r["id"]
        if rid in failed:
            fixed[rid] = "truncated_twice"
        elif any(e["unit"]["id"] in added for e in r["entries"]):
            fixed[rid] = "new_chapter"
        else:
            remaining.append(rid)
    for rid in sorted(remaining,key=lambda v:key(["marker-sample-1",v]))[:2]:
        fixed[rid] = "sample"
    return fixed


def evaluate(md,book,record,off,raw):
    data = md.bind(book,record,raw,withdrawn=off)
    stats = Counter(units=len(data["proximity"]),markers=len(data["markers"]))
    for item in data["markers"].values():
        stats[item["kind"]]+=1
        stats["cross_page"]+=int(len(item["ref"]["segments"])>1)
    for kind,state in data["issues"]:
        stats[kind+"_"+state]+=1
    for rows in data["proximity"].values():
        levels = {r[-1] for r in rows}
        stats["units_overlap"]+=int("overlap" in levels)
        stats["units_only_near"]+=int(levels=={"same_sentence"})
    return dict(stats),data["id"]


def prepare(md,watch,store):
    import ordered_desk as ui
    from catalog.services.research import book_compilation as bc,context_review as cr
    from books.knowledge import reopen
    items,access,_,stages,preview,edits,off,fresh = sources(watch)
    source,receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/md.book_review.STATUS)
    claim_head = desk.last(BASE/cr.STATUS)
    valid(len(items)==58 and receipt["origin"]["preview"]==preview and
          receipt["origin"]["edits"]==key(edits) and claim_head["checkpoint"]==CLAIMS,"changed_source")
    visible = md.book_review.active(source,head,ui.artifact(head["checkpoint"]))
    previous = ui.artifact(PREVIOUS)["result"]["units"].keys()
    claims = ui.artifact(CLAIMS)
    added = visible-previous
    valid(len(visible)==206 and len(previous)==197 and len(added)==9 and not previous-visible,
          "different_trial")
    def authorize():
        watch()
        fresh()
        valid(desk.last(BASE/md.book_review.STATUS)==head and desk.last(BASE/bc.STATUS)==source and
              desk.last(BASE/cr.STATUS)==claim_head,"changed_book")
    authorize()
    rows,seen,chosen,held = [],set(),{},set()
    for item in items:
        ed = item["edition"]
        watch()
        part = ui.artifact(receipt["books"][ed])
        idx = stages[-1][3]["index"][ed]
        valid(part["edition"]==ed and part["queue"]==idx["queue"] and
              part["entry"]["snapshot"]==idx["snapshot"],"different_volume")
        if not part["entry"]["bindings"]:
            valid(not part["summary"]["counts"]["drafts"],"missing_reading")
            continue
        authorize()
        book,records,_,_ = reopen(item,access,part,watch)
        failed = claims["books"].get(ed,{})
        selected = select(records,failed,added)
        for record in records:
            watch()
            rid = record["id"]
            uids = {entry["unit"]["id"] for entry in record["entries"]}
            valid(len(uids)==len(record["entries"]) and not seen & uids and uids<=visible,"invalid_draft")
            seen.update(uids)
            if rid not in selected:
                continue
            if rid in failed:
                valid(uids==set(failed[rid]) and all(v["state"]=="reviewed" for v in failed[rid].values()),
                      "different_recheck")
                held.add(rid)
            valid(rid not in chosen and record["source"]["model"]==MODEL,"wrong_reading")
            req,_,_ = md.prepare(book,record,withdrawn=off)
            chosen[rid] = [ed,req[0],selected[rid]]
            rows.append((selected[rid],req,lambda raw,b=book,r=record:evaluate(md,b,r,off,raw)))
        del records
    valid(held=={r for group in claims["books"].values() for r in group} and len(held)==4 and
          seen==visible and len(chosen)==len(rows),"scope_loss")
    origin = dict(source=source["checkpoint"],knowledge=head["checkpoint"],edits=key(edits),
                  preview=preview,previous=PREVIOUS,claims=CLAIMS,records=chosen,editions=len(items))
    authorize()
    return rows,origin,authorize

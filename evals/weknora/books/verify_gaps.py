"""Account for every second-read sentence, including gaps hidden by a draft-only filter."""
from collections import Counter,defaultdict
from pathlib import Path
from contexts.session import protected,safe
from books.knowledge import reopen
from d2_scholar_trial import limited
from d2_discourse_plan import valid,key,sha
from d2_ordered_units import BASE,desk
from d2_ordered_wiki import sources


def audit(check,store):
    import ordered_desk as ui
    from catalog.services.research import book_review as review,book_compilation as bc
    watch,_ = limited(store,check)
    items,access,_,_,preview,events,off,fresh = sources(watch)
    head,receipt = ui.compilation(ui.latest())
    knowledge = desk.last(BASE/review.STATUS)
    visible = review.active(head,knowledge,ui.artifact(knowledge["checkpoint"]))
    valid(receipt["origin"]["preview"]==preview and receipt["origin"]["edits"]==key(events)
          and len(items)==58,"wrong_scope")
    totals,held,labels,positions = Counter(),Counter(),Counter(),{}
    flagged,seen = set(),set()
    for item in items:
        watch()
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        valid(part["edition"]==ed,"wrong_book")
        if not part["entry"]["bindings"]:
            valid(not part["summary"]["counts"]["second"],"missing_records")
            continue
        fresh()
        book,records,_,_ = reopen(item,access,part,watch)
        for r in records:
            watch()
            context = {p["id"]:p for p in r["context"]}
            by_line = defaultdict(list)
            for e in r["entries"]:
                unit = e["unit"]
                uid = unit["id"]
                valid(uid in visible and uid not in seen,"inactive_unit")
                seen.add(uid)
                for p in e["selected"]:
                    book.verify(p["ref"])
                    by_line[p["parent"]["id"]].append([uid,p["role"],p["ref"]["id"]])
            held.update(reason for _,reason in r["holds"])
            totals.update(packets=1,packets_without_draft=int(not r["entries"]),
                          holds=len(r["holds"]),notes=int(bool(r["check"])))
            for row in r["coverage"]:
                mid = row["id"]
                ref = context[mid]
                text = "".join(book.verify(ref))
                uses = by_line.pop(mid,[])
                valid(mid not in positions and mid not in off and uses==row["uses"],"duplicate_or_missing_use")
                state = bc.STATES[row["state"]]
                totals.update([state])
                totals.update(second=1,with_uses=int(bool(uses)))
                if state=="anomaly":
                    valid(row["label"]=="原文异常","misclassified")
                    totals.update(anomaly_with_uses=int(bool(uses)),anomaly_in_draft_packet=int(bool(r["entries"])),
                                  anomaly_cross_page=int(len(ref["segments"])>1),
                                  anomaly_replacement_char=int("\ufffd" in text))
                    flagged.update(uid for uid,_,_ in uses)
                if not uses:
                    labels[row["label"]]+=1
                positions[mid] = [ed,r["id"],state,key(uses),key(text)]
            valid(not by_line,"wrong_parent")
        del records,book
    fresh()
    totals.update(affected_drafts=len(flagged),drafts=len(seen))
    valid(visible==seen and totals["second"]==len(positions) and
          all(totals[k]==head["counts"].get(k,0) for k in
              ("drafts","second","holds","notes",*bc.STATES.values())) and
          ui.compilation(ui.latest())[0]==head and desk.last(BASE/review.STATUS)==knowledge,"stale")
    proof = dict(protocol="book-gaps-1",source=head["checkpoint"],knowledge=knowledge["checkpoint"],
                 program=sha(Path(__file__)),totals=dict(totals),failures=dict(held),unselected=dict(labels),
                 positions=positions,affected=sorted(flagged),academic_acceptance=None)
    stamp = key(proof)
    store.put(stamp,proof)
    valid(store.get(stamp)==proof,"lost_report")
    print(stamp,dict(totals),dict(held),dict(labels))


if __name__=="__main__":
    safe(lambda:protected("second-reading-gaps",False,audit))

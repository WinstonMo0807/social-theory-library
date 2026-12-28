"""Count visited source windows once across the archived protocols and chapter trial."""
from collections import Counter
from ..academic_reading import digest, ensure, leaf_states


def combine(plan, assignments, leaves, legacy, readings, drafts, check):
    ensure(legacy["snapshot"]==leaves["snapshot"]==plan["snapshot"] and
           legacy["plan"]==leaves["plan"]==digest(plan), "stale_chapter")
    visits = {}
    for record in legacy["windows"]:
        i = record["index"]
        ensure(type(i) is int and 0<=i<len(assignments) and i not in visits and
               record["proof"]==assignments[i][0] and record["size"]==assignments[i][2] and
               record["covered"]==record["size"]>0 and record["holds"], "unknown_prior_state")
        visits[i] = record["proof"]
    ensure(len(visits)==legacy["counts"]["visited"]==legacy["counts"]["blocked"] and
           not legacy["counts"]["eligible"] and not legacy["counts"]["partial"], "unsupported_prior")
    ensure(readings.keys()==drafts.keys(), "missing_draft")
    overlap = len(visits.keys() & readings.keys())
    for i,slots in readings.items():
        ensure(type(i) is int and 0<=i<len(assignments) and len(slots)==assignments[i][2]>0 and
               all(x["review"] for x in slots) and drafts[i]["contexts"][:len(slots)]==
               [x["ref"] for x in slots] and not drafts[i].get("unit",{}).get("retrieval_eligible"),
               "incomplete_chapter_window")
        visits[i] = assignments[i][0]
    states = {}
    counts = Counter(books=1, windows=len(assignments), visited=len(visits), blocked=len(visits),
                     touched=0, unread=0, blank=0, eligible=0, partial=0, overlap=overlap,
                     chapter_windows=len(readings), chapter_slots=sum(map(len,readings.values())),
                     chapter_held=len(drafts), conflicts=sum(x["conflict"] for r in readings.values() for x in r))
    for i, (part,a) in enumerate(zip(plan["parts"],assignments,strict=True)):
        if not i%128:
            check()
        ensure(part["proof"]==a[0] and type(a[2]) is int and a[2]>=0, "changed_assignment")
        if i in visits:
            states[i] = dict(proof=visits[i],status="待补读")
            counts["touched"] += a[2]
        else:
            counts["unread" if a[2] else "blank"] += 1
    tally = Counter()
    for j,(_,status) in enumerate(leaf_states(leaves,plan,states)):
        if not j%2048:
            check()
        tally[status] += 1
    ensure(counts["unread"]+counts["blank"]+counts["visited"]==counts["windows"],"missing")
    return dict(snapshot=plan["snapshot"], counts=dict(counts), leaves=dict(tally),
                visited=[[i,visits[i]] for i in sorted(visits)])

"""Reconcile rebound readings by source window, without publishing or ranking them."""
from collections import Counter

from ..academic_reading import digest, ensure, leaf_states
from ..academic_units import RESULTS, VERSION

HELD = {"待补读", "原文异常"}


def reconcile(plan, leaves, assignments, model, whole, split, discourse, notes, check):
    """Inputs come from current_readings, recover, discourse.read and inspect_note.

    A sentence label is not a knowledge unit. A note adds dependencies but never
    adds a second visit. A split result cannot silently replace its failed parent.
    """
    parts = plan["parts"]
    ensure(len(assignments) == len(parts), "plan_size")
    for group in (whole, split, discourse):
        ensure(all(type(i) is int and 0 <= i < len(parts) for i in group), "bad_index")
    ensure(not whole.keys() & split.keys(), "two_parent_states")
    counts = Counter(books=1, windows=len(parts), sentences=0, visited=0, unread=0, blank=0,
                     partial=0, blocked=0, eligible=0, drafts=0, rejected=0, flagged=0,
                     clauses=0, open_clauses=0, proposals=0, relations=0,
                     touched=0, unresolved=0, complete=0)
    states, details, reasons = {}, [], Counter()
    sentence_flags, note_flags = Counter(), Counter()
    unit_ids = set()

    def units(row, proof, is_parent):
        ensure(row["proof"] == proof and row["model"] == model and row["protocol"] == VERSION
               and row["approval"] == "unreviewed" and row["status"] in RESULTS, "wrong_reading")
        for unit in row["units"]:
            ensure(unit["id"] not in unit_ids and unit["state"] == "machine_candidate", "unit_identity")
            unit_ids.add(unit["id"])
            counts["proposals"] += 1
            if is_parent and row["status"] == "有成果" and not unit["review_flags"] and unit["voice"] != "未明":
                counts["eligible"] += 1
            else:
                reasons.update(set(unit["review_flags"]))
                reasons["unknown_voice"] += unit["voice"] == "未明"
        return row["status"]

    for i, (part, (proof, _, size, _)) in enumerate(zip(parts, assignments, strict=True)):
        if i % 128 == 0:
            check()
        ensure(proof == part["proof"] and type(size) is int and size >= 0, "changed_window")
        counts["sentences"] += size
        if not size:
            ensure(i not in whole and i not in split and i not in discourse, "blank_result")
            counts["blank"] += 1
            states[i] = dict(proof=proof, status="原文异常")
            continue
        channels, holds, labels = {}, set(), set()
        covered = 0
        if i in whole:
            row = whole[i]
            status = units(row, proof, True)
            channels["whole"] = row["input"]
            labels.add(status)
            if status in HELD:
                holds.add(status)
            covered = size
        if i in split:
            row = split[i]
            ensure(row["proof"] == proof and row["index"] == i and row["model"] == model
                   and row["plan"] == leaves["plan"] and row["total"] == size
                   and row["pending"] == row["parts"] - len(row["children"]) >= 0, "wrong_recovery")
            ids = [sid for child in row["children"] for sid in child["ids"]]
            ensure(len(ids) == len(set(ids)) == row["covered"] and ids == sorted(ids)
                   and all(type(k) is int and 1 <= k <= size for k in ids)
                   and bool(row["pending"]) == (len(ids) != size), "split_coverage")
            for child in row["children"]:
                ensure(child["ids"] and child["key"] == child["reading"]["input"], "wrong_child")
                labels.add(units(child["reading"], proof, False))
            if ids:
                covered = len(ids)
                channels["split"] = digest(row)
                holds.add("split_boundaries")
        if i in discourse:
            row = discourse[i]
            clauses = [x for x in row["records"] if x["kind"] == "discourse"]
            ensure(row["snapshot"] == plan["snapshot"] and row["part"] == proof and row["model"] == model
                   and row["status"] == "unreviewed" and len(clauses) == size
                   and len({x["proof"] for x in clauses}) == size
                   and all(x["proof"] in row["proofs"] for x in clauses)
                   and all(not x["retrieval_eligible"] and not x["publication_eligible"]
                           for x in row["records"]), "wrong_sentence_reading")
            counts.update(clauses=size, relations=sum(x["kind"] == "relation" for x in row["records"]),
                          unresolved=len(row["unresolved"]))
            for x in clauses:
                counts["open_clauses"] += bool(HELD.intersection(x["functions"]))
                counts["flagged"] += bool(x["review_flags"])
                sentence_flags.update(set(x["review_flags"]))
            channels["sentences"] = digest(row)
            covered = size
            holds.add("sentence_review")
        if not channels:
            counts["unread"] += 1
            continue
        counts["touched"] += covered
        counts["visited" if covered == size else "partial"] += 1
        if holds:
            counts["blocked"] += 1
            reasons.update(holds)
        if covered == size:
            states[i] = dict(proof=proof, status="待补读" if holds else next(iter(labels)))
        details.append(dict(index=i, proof=proof, channels=channels, covered=covered, size=size,
                            outcomes=sorted(labels), holds=sorted(holds)))

    attached = []
    for pair, note in notes:
        left, right = pair
        ensure(type(left) is int and type(right) is int and right == left + 1
               and left in discourse and right in discourse, "note_without_reading")
        if "unit" in note:
            u = note["unit"]
            ensure(u["id"] not in unit_ids and u["model"] == model and u["approval"] == "unreviewed"
                   and not u["retrieval_eligible"] and not u["publication_eligible"]
                   and u["source_parts"] == [parts[j]["proof"] for j in pair]
                   and u["reading_ids"] == [r["id"] for j in pair for r in discourse[j]["records"]
                                           if r["kind"] == "discourse"], "unbound_note")
            unit_ids.add(u["id"])
            counts["drafts"] += 1
            note_flags.update(set(u["review_flags"]))
        else:
            ensure(note["status"] == "待补读", "invalid_hold")
            counts["rejected"] += 1
            note_flags[note.get("rejected", "no_proposal")] += 1
        attached.append([list(pair), digest(note)])
    ensure(len({v[1] for v in attached}) == len(attached), "duplicate_note")
    leaf_counts = Counter()
    for n, (_, state) in enumerate(leaf_states(leaves, plan, states)):
        if n % 2048 == 0:
            check()
        leaf_counts[state] += 1
    counts.update(leaves=sum(leaf_counts.values()), complete=counts["visited"]-sum(
        bool(v["holds"]) and v["covered"] == v["size"] for v in details))
    ensure(counts["visited"] + counts["unread"] + counts["partial"] + counts["blank"] == len(parts),
           "missing_window")
    return dict(snapshot=plan["snapshot"], plan=leaves["plan"], model=model, windows=details,
                notes=attached, counts=dict(counts), leaf_states=dict(leaf_counts),
                flags=dict(+reasons), sentence_flags=dict(sentence_flags),
                note_flags=dict(note_flags), human_review=None)

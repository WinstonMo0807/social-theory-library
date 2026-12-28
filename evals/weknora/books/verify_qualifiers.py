"""Audit passage leads and their blind spots. Does not score scholarly relevance or write accounts."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path

from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


OLDER = "539b047c8263556a512eda60b707032e84daa4433c1fb4df2a044aae07edd9b9"


def grade(book, chapter, view, check, older):
    """Existing machine roles are a consistency control, never adjudicated reference answers."""
    from catalog.services.research import chapter_qualifiers as cq
    stats = Counter(chapters=1, lines=len(chapter.thread.rows), drafts=chapter.thread.counts["drafts"])
    active = set()
    targets, proposed, seen = defaultdict(set), defaultdict(set), set()
    for row in chapter.thread.rows:
        for uid,role,pid in row["uses"]:
            active.add(uid)
            if role in ("qualifies","opposes","revises"):
                targets[uid,row["original"]].add(pid)
    valid(len(active) == stats["drafts"], "lost_claims")
    edges = chapter.links()
    for edge in edges:
        check()
        uid = edge["proposal"]
        valid(uid in active and not any(edge[k] for k in
              ("publication_eligible","retrieval_eligible","speaker_verified"))
              and edge["approval"] == "unreviewed" and edge["meaning"] == "unverified", "unsafe")
        source, target = [chapter.thread.rows[edge[k]] for k in ("source_index","target_index")]
        valid([uid,"supports",edge["basis"]] in source["uses"], "unbound_origin")
        for pid in edge["refs"]:
            book.verify(chapter.proofs[pid])
        if edge["match"]:
            valid(len(edge["match"]) == 2 and len({"".join(book.verify(chapter.proofs[p]))
                  for p in edge["match"]}) == 1, "changed_word")
        valid(edge["id"] in chapter.graph.affected([edge["focus"]])
              and edge["id"] in chapter.graph.affected([uid]), "missing_dependency")
        stats.update([edge["method"], edge["visibility"], edge["category"]])
        proposed[uid,target["original"]].add(edge["focus"])
        if edge["visibility"] == "chosen":
            continue
        seen.add(uid)
        stats.update(links=1, cross_section=int(source["run"] != target["run"]),
                     other_input=int(target["part"] != source["part"]),
                     beyond_two=int(abs(edge["source_index"]-edge["target_index"]) > 2),
                     missing_scope=int(not view.entries[uid]["unit"]["scope"].strip()),
                     prior_revisit=int(target["original"] in view.entries[uid]["unit"]["revisit"]))
    stats.update(with_leads=len(seen), role_pairs=len(targets), exact_overlaps=0,
                 matching_parent=len(targets.keys() & proposed.keys()))
    for u,parent in targets.keys() & proposed.keys():
        proof = chapter.proofs[parent]
        def span(p):
            return cq.roles.interval(book, proof, chapter.proofs[p])
        if any(span(a)[0] < span(b)[1] and span(b)[0] < span(a)[1]
               for a in targets[u,parent] for b in proposed[u,parent]):
            stats["exact_overlaps"] += 1
    stats["cards"] = len(list(cq.cards(view, chapter, "", check)))
    from catalog.services.research import source_neighbours as nearby
    stats["windows"] = len(list(nearby.cards(view, chapter, "", check)))
    # Screen volume and unique source positions differ when windows overlap.
    # Do not equate any of these counts with time saved or judgement quality.
    for radius in (0,1,2):
        groups = list(nearby.groups(chapter, check, radius=radius))
        appearances = [i for group in groups for i in group["indices"]]
        stats[f"shown{radius}"] = len(appearances)
        stats[f"distinct{radius}"] = len(set(appearances))
        if radius == 2:
            merged = list(nearby.compact(groups))
            before = [(w["anchor"],u) for w in groups for u in w["claims"]]
            after = [(i,u) for w in merged for u,anchors in w["claims"].items() for i in anchors]
            shown = [i for w in merged for i in w["indices"]]
            valid(len(merged) == stats["windows"] and sorted(before) == sorted(after)
                  and set(shown) == set(appearances), "changed_window_count")
            stats["compact_lines"] = len(shown)
            stats["separate"] = len(groups)
    for label, cohort in (("old", active & older), ("later", active - older)):
        wanted = {k for k in targets if k[0] in cohort}
        flagged = {k for k in proposed if k[0] in cohort}
        stats[label+"_drafts"] = len(cohort)
        stats[label+"_targets"] = len(wanted)
        stats[label+"_pieces"] = sum(len(targets[k]) for k in wanted)
        stats[label+"_signal"] = sum(bool(list(cq.markers(book, row, chapter.proofs)))
                                    for row in chapter.thread.rows
                                    for u, parent in wanted if row["original"] == parent)
        stats[label+"_matches"] = len(wanted & flagged)
        stats[label+"_proposed"] = len(flagged)
        for radius in (0,1,2):
            pairs = set()
            for group in nearby.groups(chapter, check, radius=radius):
                for uid in cohort.intersection(group["claims"]):
                    pairs.update((uid,chapter.thread.rows[i]["original"]) for i in group["indices"])
            stats[f"{label}_scope{radius}"] = len(pairs)
            stats[f"{label}_seen{radius}"] = len(pairs & wanted)
            stats[f"{label}_remote{radius}"] = len(flagged - pairs)
    return stats


def verify_pages(book, chapter, part, records, read, retired, check):
    """Only entire, contiguous second readings qualify. Never write Markdown into the vault."""
    from catalog.services.retrieval import section_notebook as sn
    thread = chapter.thread
    if thread.counts["missing"]:
        return Counter(unfinished=1)
    queue = read(part["queue"])
    atlas = read(queue["atlas"])
    plan = book.plan(check, 780)
    present = {u for r in thread.rows for u,_,_ in r["uses"]}
    captured = set()
    stats = Counter(assembled=1)
    for number in thread.group["runs"]:
        check()
        packet_ids = {p["input"] for p in queue["runs"][number]["packets"]}
        parts = sorted([r for r in records if r["source"]["initial"] in packet_ids], key=lambda r:r["start"])
        off = set(retired) | {e["unit"]["id"] for r in parts for e in r["entries"]
                              if e["unit"]["id"] not in present}
        view = sn.oc.project(book, parts, off)
        args = (book,plan,atlas,queue,number,parts,view,{},check)
        page = sn.build(*args,withdrawn=off)
        valid(page is not None, "hidden_section")
        data, refs = page
        lines = [r for r in thread.rows if r["run"] == number]
        valid([r["proof"] for r in data["sentences"]] == [r["original"] for r in lines]
              and data["approval"]=="unreviewed" and not data["publication_eligible"]
              and not data["retrieval_eligible"], "changed_order")
        for row, sentence in zip(lines,data["sentences"],strict=True):
            valid(row["uses"] == [[u,role,k] for u,k,role in sentence["uses"]]
                  and refs[row["original"]] == thread.proofs[row["original"]], "changed_uses")
        wanted = data["blocks"].keys()
        valid(not captured.intersection(wanted) and wanted <= present, "different_blocks")
        captured.update(wanted)
        stats.update(sections_built=1, bound_lines=len(lines), bound_blocks=len(wanted),
                     bound_shared=len(data["shared"]), bound_uses=data["counts"].get("uses",0))
        if not wanted:
            continue
        output = sn.markdown(book,page,view,sorted(wanted))
        valid(all(output.count(" ^"+view.notes[u]+"\n") == 1 for u in wanted), "missing_block")
        stats.update(backlinks=output.count("[[#^"))
        # Remove the most reused judgement from this in-memory projection. Other
        # readings of the same passage must stay accessible under their original id.
        uid = next(iter(next(iter(data["shared"].values())))) if data["shared"] else min(wanted)
        subset = sn.build(*args,withdrawn=off|{uid})
        keep = wanted - {uid}
        valid(subset and subset[0]["blocks"] == {u:data["blocks"][u] for u in keep}
              and not any(u == uid for row in subset[0]["sentences"] for u,_,_ in row["uses"]),
              "withdrawal_leak")
        if keep:
            valid(view.notes[uid] not in sn.markdown(book,subset,view,sorted(keep)), "stale_link")
        valid(sn.build(*args,withdrawn=off|{lines[0]["original"]}) is None, "stale_section")
        stats.update(simulated=1)
    valid(captured == present, "omitted_notes")
    return stats


def audit(check, store, after):
    import ordered_desk as ui
    from catalog.services.research import chapter_qualifiers as cq, book_review, scan_dependencies as policy
    from catalog.services.research import source_neighbours as nearby
    from catalog.services.academic_links import MentionIndex,vocabulary
    from books import knowledge
    from catalog.services.retrieval import section_notebook as sn
    watch,budget = limited(store,check)
    items,access,_,_,preview,events,retired,fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/book_review.STATUS)
    layout = desk.last(BASE/policy.STATUS)
    live = ui.artifact(head["checkpoint"])
    visible = book_review.active(source, head, live)
    baseline = ui.artifact(OLDER)
    older = baseline["result"]["units"]
    valid(older.items() <= live["result"]["units"].items() and len(older) == 279
          and baseline["result"]["scope"] == live["result"]["scope"], "not_same_cohort")
    vocab = MentionIndex(vocabulary(set()))
    valid(source["checkpoint"] == after == layout["source"] and layout["knowledge"] == head["checkpoint"]
          and receipt["origin"]["edits"] == key(events) and receipt["origin"]["preview"] == preview
          and len(items) == 58, "stale_scope")

    def current():
        watch()
        fresh()
        valid(desk.last(BASE/book_review.STATUS) == head and ui.compilation(ui.latest())[0] == source
              and desk.last(BASE/policy.STATUS) == layout, "moved")

    totals, sections, held = Counter(), {}, Counter()
    for n,item in enumerate(items,1):
        watch()
        part = ui.artifact(receipt["books"][item["edition"]])
        valid(part["ordinal"] == n and part["edition"] == item["edition"], "wrong_volume")
        groups = cq.candidates(part["summary"])
        for g in part["summary"]["groups"]:
            if g not in groups:
                held.update(["no_drafts" if not g["counts"]["drafts"] else "unconnected"])
                held["drafts"] += g["counts"]["drafts"]
        if not groups:
            continue
        current()
        book, records, _, _ = knowledge.reopen(item, access, part, watch)
        view = book_review.EditionReview(book, records, visible, watch)
        found = {}
        for chapter in cq.dossiers(view, records, part, ui.artifact, vocab, watch, withdrawn=retired):
            check()
            counts = grade(book, chapter, view, watch, older.keys())
            counts.update(verify_pages(book,chapter,part,records,ui.artifact,retired,watch))
            root = str(chapter.thread.group["root"])
            valid(root not in found, "duplicate_root")
            found[root] = dict(counts=dict(counts), links=[e["id"] for e in chapter.links()],
                               seal=chapter.thread.seal)
            totals.update(counts)
            print("edition", n, "root", root, dict(counts), flush=True)
        valid(len(found) == len(groups), "incomplete")
        sections[item["edition"]] = found
        del view, book, records
        budget.measure(0, "chapter_cues")
    current()
    valid(vocab.fingerprint == MentionIndex(vocabulary(set())).fingerprint and
          totals["drafts"] + held["drafts"] == len(visible) and
          totals["chapters"]+held["unconnected"]+held["no_drafts"] == source["counts"]["groups"], "lost_scope")
    result = dict(version=cq.VERSION,source=after,knowledge=head["checkpoint"],layout=layout["checkpoint"],
                  baseline=OLDER, neighbour_rule=sha(Path(nearby.__file__)),
                  terms=vocab.fingerprint,inventory=key(items),sections=sections,counts=dict(totals),
                  excluded=dict(held),program=[sha(Path(p)) for p in (__file__,cq.__file__,cq.context.__file__)],
                  sections_program=sha(Path(sn.__file__)),publication=False,academic_acceptance=None)
    uid = key(result)
    store.put(uid,result)
    valid(ui.artifact(uid) == result, "lost_audit")
    current()
    print(uid, dict(totals), dict(held), flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--after", required=True)
    args = parser.parse_args()
    safe(lambda:protected("chapter-qualifiers",False,lambda check,store:audit(check,store,args.after)))

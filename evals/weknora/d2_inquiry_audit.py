"""Source and withdrawal audit for private scholarly inquiry drafts. No new inference."""
from argparse import ArgumentParser
from collections import Counter
from d2_inquiry import ROOT, MODEL, identity, sources, protocol, locked, guarded, safe, freeze, valid, key, desk, sha
from pathlib import Path


def test_withdrawals(w,checked,view,entries,check):
    targets = set()
    for e in entries:
        row = e["decision"]
        targets.update([row["outline"],row["input"],row["response"]])
        if e["claim"]:
            targets.update([e["claim"],view.notes[e["claim"]]])
    # Simulate page retraction throughout the source range, including hidden dependencies.
    dependencies = {}
    for item in entries:
        record = item["decision"]
        refs = [w.lines[w.by_id[k]].row.proof for k in record["source_ids"]]
        parts = [r["ref"] for r in record["proofs"]]
        deps = set(record["source_ids"]) | {record[k] for k in ("input","response","source","outline")}
        if item["claim"]:
            deps.update([item["claim"],view.notes[item["claim"]]])
        for ref in refs+parts:
            deps.add(ref["id"])
            for segment in ref["segments"]:
                page = segment["page_id"]
                targets.add(page)
                deps.add(page)
        dependencies[record["input"]] = deps
    changed,unaffected,partial = 0,0,0
    for t in sorted(targets):
        check()
        new,remaining = w.project(checked,MODEL,check,[t])
        want = [item for item in entries if t not in dependencies[item["decision"]["input"]]]
        valid(remaining==want and len(want)<len(entries),"stale_draft")
        expected = {k for item in want if item["claim"] for k in [item["claim"],*item["related"]]}
        valid(new.notes=={k:view.notes[k] for k in expected} and
              all(new.graph.nodes[k]==view.graph.nodes[k] for k in new.graph.nodes),"changed_neighbor")
        changed+=len(entries)-len(want)
        unaffected+=len(want)
        partial+=bool(want)
    restored,again = w.project(checked,MODEL,check)
    valid(restored.dependency_map()==view.dependency_map() and again==entries,"not_restored")
    return dict(simulations=len(targets),removed=changed,retained=unaffected,partial=partial)


def record(check,store,args):
    from catalog.services.retrieval import inquiry_locations as il
    from django.contrib.auth import get_user_model
    from reading.academic_reference import research_reference
    from reading import research
    desk.verify_directory(ROOT)
    spec = locked(ROOT/"plan.json",args.plan)
    result = locked(ROOT/"answers.json",args.answers)
    valid(protocol()==spec["protocol"] and result["plan"]==args.plan and
          result["state"]=="private_review","changed_protocol")
    reader = get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    stats,issues,roles,shared,by_prior = Counter(),Counter(),Counter(),Counter(),Counter()
    books = {}
    for n,w,probes,current in sources(check,store):
        current()
        valid(identity(w,probes)==spec["books"][str(n)],"wrong_range")
        checked = []
        for probe,(handle,answer,bound) in zip(probes,result["books"][str(n)],strict=True):
            check()
            raw = store.get(handle)
            valid(handle==w.request(probe,MODEL)[0] and key(raw)==answer and
                  key(w.bind(probe,MODEL,raw))==bound,"wrong_result")
            checked.append((probe,raw))
        view,entries = w.project(checked,MODEL,check)
        nav = il.Locations(w,checked,MODEL,check)
        valid(len(nav.by_input)==len(checked),"missing_navigation")
        for probe,raw in checked:
            check()
            handle = raw["input"]
            parts = nav.by_input[handle]
            family = nav.other_questions(handle)
            exact = nav.other_questions(handle,exact=True)
            valid(set(exact)<=set(family) and all(handle in nav.other_questions(u) for u in family),"asymmetric")
            stats.update(generic=int(parts["generic"]),frames=len(parts["frames"]),
                         shared_questions=int(bool(family)),shared_clips=int(bool(exact)))
            missing = il.Locations(w,checked,MODEL,check,[probe.key])
            valid(set(missing.by_input)==set(nav.by_input)-{handle} and
                  all(handle not in missing.other_questions(u) for u in missing.by_input),"stale_link")
            stats.update(link_withdrawals=1)
        reader.refresh_from_db()
        valid(reader.is_active and not reader.is_staff,"reader")
        opened = set()
        for item in entries:
            v = item["decision"]
            probe = item["probe"]
            issues.update(v["issues"])
            stats.update(questions=1,quotes=len(v["proofs"]),remote=sum(p["remote"] for p in v["proofs"]),
                         clips_across=sum(len(p["ref"]["segments"])>1 for p in v["proofs"]),
                         speaker_word=int(bool(v["speaker"])),revisit=len(v["revisit"]),
                         unexamined=int(bool(v["revisit"])),explicit_gap=int(bool(v["gap"])))
            stats[v["status"]]+=1
            by_prior[probe.old_state+"_"+v["status"]]+=1
            if item["claim"]:
                uses = [p["role"] for p in v["proofs"]]
                roles.update(uses)
                parents = [p["parent"]["id"] for p in v["proofs"]]
                distinct = set(parents)
                shared.update(distinct)
                stats.update(multiple_sentences=int(len(distinct)>1),same_sentence=int(len(parents)>len(distinct)),
                             multiple_roles=int(len(set(uses))>1),has_remote=int(any(p["remote"] for p in v["proofs"])),
                             counter=int(bool(set(uses)&{"revises","opposes","qualifies"})),
                             with_gap=int(bool(v["gap"])),open_revisit=int(bool(v["revisit"])))
            refs = [ref for p in v["proofs"] for ref in (p["ref"],p["parent"])]
            refs.extend(ref for f in nav.by_input[v["input"]]["frames"] for ref in f["parts"].values())
            if v["speaker"]:
                refs.append(v["speaker"])
            for ref in refs:
                if ref["id"] in opened:
                    continue
                check()
                claim = research_reference(reader,w.book,ref)
                out = research.resolve_reference(claim["reference"],research.citation_reader(reader),strict=True)
                valid(out["quote"]=="\n".join(w.book.verify(ref)) and out["source_status"]=="available","literal")
                opened.add(ref["id"])
                stats.update(reopened=1,multipage=int(len(ref["segments"])>1))
        current()
        stats.update(wiki=len(view.notes),edges=len(view.graph.collection(kind="relation")))
        md = view.markdown(list(view.notes)) if view.notes else ""
        valid(all("^"+v in md for v in view.notes.values()) and "私有" in md if view.notes else not md,"blocks")
        checks = test_withdrawals(w,checked,view,entries,check)
        stats.update(checks)
        current()
        books[str(n)] = dict(dag=key(view.dependency_map()),navigation=nav.stamp,markdown=key(md),checks=checks)
        print("through",n,len(entries),len(view.notes),checks["simulations"],flush=True)
    stats["shared_sentences"] = sum(x>1 for x in shared.values())
    valid(stats["questions"]==33 and spec["books"].keys()==books.keys() and
          all(stats[k]==result["counts"][k] for k in ("quotes","remote","held","candidate")),"omitted")
    current()
    audit = dict(plan=args.plan,answers=args.answers,books=books,stats=dict(stats),issues=dict(issues),
                 navigation=[sha(Path(m.__file__)) for m in (il,il.speech)],
                 roles=dict(roles),prior=dict(by_prior),state="private_review")
    print("audit",freeze(ROOT/"audit.json",audit),dict(stats),dict(issues),dict(roles),dict(by_prior))


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("plan")
    parser.add_argument("answers")
    args = parser.parse_args()
    safe(lambda:guarded("inquiry-review",lambda check,store:record(check,store,args)))

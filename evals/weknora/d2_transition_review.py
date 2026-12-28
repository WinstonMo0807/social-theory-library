"""Paired ablation, including gaps and source checks. Never score displaced cases as ground truth."""
from argparse import ArgumentParser
from collections import Counter, defaultdict

from d2_transition_scan import (TRIAL, MODEL, valid, safe, guarded, locked, key, freeze, protocol,
                                experiments, identity)
from d2_work import desk


def review(check,store,args):
    from django.contrib.auth import get_user_model
    from reading.academic_reference import research_reference
    from reading import research
    from catalog.services.retrieval import argument_evidence as ev

    desk.verify_directory(TRIAL)
    plan = locked(TRIAL/"plan.json", args.plan)
    receipts = locked(TRIAL/"responses.json", args.results)
    valid(plan["protocol"]==protocol() and receipts["plan"]==args.plan and
          len(receipts["results"])==len(plan["cases"])==40 and receipts["state"]=="unreviewed","scope")
    reader = get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    index, counts, reasons, relations = 0, defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    trials, real_cases, stats = [], [], Counter()
    for book, records, current in experiments(check,store,plan["selection"]):
        cases = identity(book,records)
        valid(cases and cases==plan["cases"][index:index+len(cases)], "different_cases")
        reader.refresh_from_db()
        valid(reader.is_active and not reader.is_staff, "user")
        located, visible = set(), []
        results = {}
        for meta,a,b in records:
            current()
            case,receipt = cases.pop(0), receipts["results"][index]
            valid(case["input"]==receipt["input"], "handle")
            answer = store.get(receipt["input"])
            value = ev.bind(book,a,b,MODEL,answer)
            valid(key(answer)==receipt["answer"] and key(value)==receipt["bound"], "changed")
            arm = case["arm"]
            results[arm] = (case,value,index,(a,b,MODEL,answer))
            index += 1
            c = counts[arm]
            c.update(samples=1,context=case["context"], clauses=int(len(value["clauses"])==2),
                     proposed=int(value["relation"]!="证据不足"), candidate=int(value["status"]=="candidate"),
                     bound_voices=len(value["suggested_voices"]), flags=int(bool(value["review"])))
            reasons[arm].update([value["gap"]])
            relations[arm].update([value["relation"]])
            if arm != "displaced":
                for ref in [a["row"].proof,b["row"].proof,*value["clauses"].values(),
                            *value["suggested_voices"].values(),*a["context"],*b["context"]]:
                    if ref["id"] in located:
                        continue
                    check()
                    claim = research_reference(reader,book,ref)
                    out = research.resolve_reference(claim["reference"],research.citation_reader(reader),
                                                     strict=True)
                    valid(out["quote"]=="\n".join(book.verify(ref)) and out["source_status"]=="available",
                          "wrong_source")
                    located.add(ref["id"])
                    stats.update(reopened=1,multipage=int(len(ref["segments"])>1))
            if arm in {"wide","displaced"}:
                local = arm=="wide"
                base = "near" if local else "intact"
                orig, original, oi, sample = results[base]
                valid(orig["pair"]==meta["pair"] and orig["source"][1]==case["source"][1]
                      and (orig["source"][0]==case["source"][0])==local, "unpaired")
                changed = original["relation"]!=value["relation"]
                stable = not changed and original["clauses"]==value["clauses"]
                usable = original["status"]=="candidate"
                also = value["status"]=="candidate"
                if local:
                    valid(case["context"]>=orig["context"], "context_regressed")
                    # A sample with no change in context cannot inform a context effect.
                    stats.update(widened=int(case["context"]>orig["context"]),
                                 local_changed=int(changed), both_local=int(usable and also),
                                 became_candidate=int(also and not usable), lost_candidate=int(usable and not also),
                                 stable_candidate=int(usable and also and stable))
                else:
                    stats.update(adjacent_only=int(usable and not also),displaced_only=int(also and not usable),
                                 both=int(usable and also), neither=int(not (usable or also)),
                                 same_proposal=int(usable and also and not changed))
                trials.append(dict(ordinal=case["ordinal"], pair=case["pair"], kind=case["kind"],
                                   first=original["relation"],second=value["relation"],
                                   structural=[usable,also], gap=[original["gap"],value["gap"]],
                                   source_agreement=stable, local=local))
                if not local:
                    # Never use control text or classifications to construct source claims.
                    # Keep every real pair available for review. Do not nominate controls for a notebook.
                    real_cases.append([case["ordinal"],oi,orig["pair"],original["status"]])
                    visible.append(sample)
                results = {}
        valid(not results, "dangling_pair")
        if visible:
            notes = ev.notebook(book,visible)
            stats.update(blocks=len(notes.notes),edges=len(notes.graph.collection(kind="relation")))
            if notes.notes:
                text = notes.markdown(list(notes.notes))
                valid(all("^"+v in text for v in notes.notes.values()), "broken_link")
            for k in [*notes.notes,*notes.proofs]:
                check()
                hidden = ev.notebook(book,visible,[k])
                valid(hidden.graph.nodes.keys()==notes.graph.nodes.keys()-notes.graph.affected([k]),
                      "withdrawal")
                stats.update(withdrawals=1)
            valid(notes.dependency_map()==ev.notebook(book,visible).dependency_map(), "restore")
        current()
    valid(index==40 and len(trials)==20 and len(real_cases)==12 and
          stats["edges"]==counts["intact"]["candidate"] and stats["blocks"]==3*stats["edges"], "incomplete")
    current()
    result = dict(plan=args.plan,results=args.results,trials=trials,counts=dict(counts),gaps=dict(reasons),
                  relations=dict(relations),stats=dict(stats),sample=real_cases,state="review_only")
    print("audit", freeze(TRIAL/"audit.json",result), dict(stats), flush=True)
    for name in counts:
        print(name, dict(counts[name]),dict(reasons[name]),dict(relations[name]))


if __name__=="__main__":
    parser = ArgumentParser()
    parser.add_argument("plan")
    parser.add_argument("results")
    args = parser.parse_args()
    safe(lambda:guarded("transition-check",lambda check,store:review(check,store,args)))

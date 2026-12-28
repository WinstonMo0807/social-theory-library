"""Count the actual interaction of posting windows with held and reread sentences.

Reopen a pair before binding a candidate. Never release the words, draft text, reader identity
or selected coordinates in the summary. No labels for relevance are inferred here.
"""
from argparse import ArgumentParser
from collections import Counter,defaultdict
from pathlib import Path

from books import term_census
from contexts.session import protected,safe
from d2_discourse_plan import key,sha,valid
from d2_scholar_trial import limited


def inspect(after,census,check,store):
    from catalog.services.research import reading_terms as rt
    import book_review_desk as ui
    watch,budget = limited(store,check)
    items,select,current,ctx = term_census.environment(after,watch)
    baseline = ui.artifact(census)
    valid(baseline["program"]==sha(Path(term_census.__file__))
          and baseline["code"]==[sha(Path(m.__file__)) for m in (ui,rt)]
          and not baseline["publication"] and baseline["academic_acceptance"] is None
          and all(baseline[k]==ctx[k] for k in ("source","knowledge","layout","manifest","vocabulary"))
          and set(baseline["books"])==set(map(str,range(1,59))),"changed_census")
    works = {i["work"] for i in items}
    layout = ui.artifact(ctx["layout"])
    origins = defaultdict(list)
    targets = []
    totals = Counter()
    def eligible_work(ed,hit):
        obj = ed.index.entries[hit.key]
        return obj["target"] if obj["kind"]=="work" else None
    for n in range(1,59):
        current()
        info = baseline["books"][str(n)]
        if not info["seeds"] and items[n-1]["edition"] not in layout["by_edition"]:
            continue
        ed,_ = select(n,works)
        for group,seeds in ed.seeds.items():
            for seed in seeds:
                origins[group].append((n,seed.unit,eligible_work(ed,seed.hit)))
        for group,hits in ed.mentions.items():
            watch()
            for hit in hits:
                if hit.page not in ed.intervals.sentences:
                    continue
                right,line = ed.verify(hit)
                mids = set(ed.intervals.dependencies(line)) - {s["page_id"] for s in line["segments"]}
                excluded = mids & ed.intervals.held
                if excluded:
                    kind = "held"
                    valid(any(r==right for r in ed.book.literal(ed.text(hit),watch)),"lost_raw_match")
                elif mids-{right["id"],line["id"]}:
                    kind = "crossing"
                else:
                    continue
                totals[kind] += 1
                targets.append((n,group,right["id"],kind,eligible_work(ed,hit)))
        del ed
        budget.measure(0,"target-pass")
    valid(totals["held"]==baseline["totals"]["held_postings"],"different_holds")
    grouped = defaultdict(list)
    distinct = defaultdict(set)
    for j,group,position,kind,target_work in targets:
        seen = set()
        first = None
        for i,unit,source_work in origins.get(group,()):
            if i==j:
                continue
            scope = {items[x-1]["work"] for x in (i,j)}
            if any(k is not None and k not in scope for k in (target_work,source_work)):
                continue
            seen.add(unit)
            if first is None:
                first = i,unit
        if seen:
            distinct[kind].update(seen)
            i,unit = first
            grouped[i,j].append((kind,group,position,unit))
            totals[kind+"_reachable"] += 1
    valid(ui.term_guide()[2].fingerprint==ctx["vocabulary"],"changed_terms")
    def audit(kind,a,b,group,position,unit):
        seed = next(s for s in a.seeds[group] if s.unit==unit)
        hit, = [h for h in b.mentions[group] if b.verify(h)[0]["id"]==position]
        word,line = b.verify(hit)
        trace = set()
        for s in line["segments"]:
            for _,_,ref in b.intervals.sentences[s["page_number"]]:
                if any(part["page_id"]==s["page_id"] and part["start"]<s["end"]
                       and s["start"]<part["end"] for part in ref["segments"]):
                    trace.add(ref["id"])
        present = hit in list(b.available(group))
        inputs = a,b,group,seed,hit
        if kind=="held":
            valid(not present and trace & b.intervals.held,"visible_held")
            try:
                rt.bind(*inputs)
            except ValueError as exc:
                valid(str(exc)=="disputed_target","unexpected_failure")
            else:
                raise ValueError("direct_binding_permitted")
            controls = 1
        else:
            graph,node,points = rt.bind(*inputs)
            extra = trace-{word["id"],line["id"]}
            valid(present and extra and not trace & b.intervals.held and points[2]==line
                  and not node["retrieval_eligible"] and not node["publication_eligible"],"wrong_path")
            withdrawn = extra | {p["page_id"] for p in line["segments"]+seed.part["ref"]["segments"]}
            for off in withdrawn:
                valid(node["id"] in graph.affected([off]) and rt.bind(*inputs,withdrawn={off}) is None,
                      "dependent_link_survived")
            valid(rt.bind(*inputs,withdrawn={"unrelated"})[1]==rt.bind(*inputs)[1]==node,"failed_restore")
            controls = len(withdrawn)
        return seed,hit,controls
    # One reproducible origin per reachable destination. Reopen in the exact two-book scope.
    tests = []
    for (i,j),cases in sorted(grouped.items()):
        current()
        scope = {items[x-1]["work"] for x in (i,j)}
        a,_ = select(i,scope)
        b,_ = select(j,scope)
        expected = {}
        checks = Counter()
        for kind,group,position,unit in cases:
            watch()
            seed,hit,count = audit(kind,a,b,group,position,unit)
            expected[id(seed),id(hit)] = kind
            checks[kind] += 1
            totals[kind+"_controls"] += count
        valid(len(expected)==len(cases),"duplicate_paths")
        # Compare against the public generator, not just direct graph binding.
        got = {(id(seed),id(hit)) for src,dst,_,seed,hit in rt.matches(a,b,"",watch)
               if src is a and dst is b and (id(seed),id(hit)) in expected}
        valid(got=={k for k,v in expected.items() if v=="crossing"},"different_selection")
        tests.append(dict(source=i,target=j,counts=dict(checks)))
        del a,b
        budget.measure(0,"pair-boundaries")
    for kind in ("held","crossing"):
        totals[kind+"_units"] = len(distinct[kind])
        valid(sum(t["counts"].get(kind,0) for t in tests)==totals[kind+"_reachable"],
              "incomplete_test")
    current()
    valid(ui.term_guide()[2].fingerprint==ctx["vocabulary"],"changed_terms")
    report = dict(census=census,program=sha(Path(__file__)),counts=dict(totals),pairs=tests,
                  publication=False,academic_acceptance=None,model_calls=0)
    store.put(key(report),report)
    valid(ui.artifact(key(report))==report,"unverified")
    print("targets",key(report),report["counts"],tests)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--census",required=True)
    args = cli.parse_args()
    safe(lambda:protected("target-dependencies",False,
                          lambda check,store:inspect(args.after,args.census,check,store)))

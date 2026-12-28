"""Audit what would change on the local Wiki and graph, without native writes or acceptance."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from books import compile_book, knowledge as k, shelf_step
from contexts.session import protected,safe
from d2_discourse_plan import BASE,desk,key,sha,valid


def run(check,store,args):
    import book_review_desk as ui
    from catalog.services.research import (book_review,book_knowledge as bk,reading_attribution as ra,
                                           scan_dependencies as sd,scan_queue,reading_alternatives as alt)
    fetch = compile_book.fetcher(store)
    plan,items,access,receipt,current = shelf_step.prepare(check,store,args)
    status = desk.last(BASE/sd.STATUS)
    policy = fetch(plan["layout"])
    sources = fetch(plan["knowledge"])
    visible = alt.usable(sources,status,policy,sd.VERSION,scan_queue.INDEX)
    heads = (desk.last(BASE/ra.rr.bc.STATUS),desk.last(BASE/book_review.STATUS))
    from catalog.services.research import reading_sections as sections
    all_cases,cards,panels,owners,group_counts = {},{},{},{},{}
    seen = set()
    stats = Counter()
    def inspect(n,book,records,units):
        current()
        ed = items[n-1]["edition"]
        part = fetch(receipt["books"][ed])
        view = book_review.EditionReview(book,records,units,check)
        findings = ra.assess(book,part,records,fetch,check)
        valid(findings.keys()==view.entries.keys() and not seen & findings.keys(),"wrong_scope")
        seen.update(findings)
        stats.update(ra.totals(findings))
        hints = sections.analyze(view,check)
        owners.update(hints)
        group_counts[str(n)] = sections.totals(hints)
        full = []
        for card in sections.cards(view,findings,hints,"",check):
            cid = card["id"]
            full.append(cid)
            panels[cid] = [key([ref["id"],i,label]) for ref,label in card["evidence"]
                           if label.startswith("篇章〔") for i in range(len(ref["segments"]))]
        valid(len(full)==len(set(full))==len(hints.keys() | {u for u,v in findings.items() if v["reasons"]}),
              "wrong_cards")
        if findings:
            cards[ed] = full
        all_cases.update({uid:v for uid,v in findings.items() if v["reasons"]})
        limited = book_review.EditionReview(book,records,ra.eligible(visible,findings),check)
        valid(limited.entries.keys()=={uid for uid in view.entries if uid in visible
                                       and not findings[uid]["hold"]},"missed_screen")
    stamp,base,graph,guide,verified,state,_,links,pages,public = k.run(
        check,store,False,inspect_book=inspect,expected=heads)
    current()
    active = set(links)
    valid(base==sources["result"] and stamp==plan["knowledge"] and active==seen,"wrong_graph")
    retired = set(state[1])
    locations = set(policy["contexts"])
    def replay(extra,expected):
        current()
        state[:] = [key([args.after,sorted(extra)]),retired|extra]
        graph.task.sync()
        valid(not (active-expected)&graph.task.readings.pages.keys(),"stale_unit")
        snap = k.check_links(graph,verified,check)
        valid(snap["units"].keys()==expected and snap["units"].items()<=base["units"].items(),
              "other_drafts_changed")
        return snap,sd.render(graph,expected,check)

    # Never use the restored/unfiltered graph as the baseline for a further restriction.
    prior,preview = replay(locations,set(visible))
    valid(prior==policy["disputed"] and preview==policy["preview"],"lost_layout_holds")
    title = {u for u,item in all_cases.items() if item["hold"]}
    voice = {u for u,item in all_cases.items() if ra.CAUTION.intersection(item["reasons"])}
    steps = {}
    contribution = {u for u,v in owners.items() if v["review_owner"]}
    for name,group in (("heading",title),("plus_voice",title|voice),("plus_sections",title|voice|contribution)):
        expected = visible-group
        held = group & visible
        result,rendered = replay(locations|group,expected)
        diff = bk.delta(prior,result)
        changed = set(diff["pages"]["changed"])
        valid(set(diff["units"]["removed"])==held and not diff["units"]["added"]
              and not diff["units"]["changed"] and not diff["pages"]["removed"]
              and not diff["pages"]["added"] and changed=={graph.task.targets[u] for u in held
                                                           if u in graph.task.targets},"wrong_delta")
        for uid in held:
            for pid,_ in links[uid].evidence:
                valid(all(v.unit!=uid for _,_,v in graph.lookup(excerpt=pid)),"leaked_backlink")
        cold = bk.BookKnowledge(guide,links,pages,public,lambda:tuple(state),check)
        valid(k.check_links(cold,verified,check)==result and sd.render(cold,expected,check)==rendered,
              "different_cold_result")
        state[:] = [key(["return",name,args.after]),retired|locations]
        graph.task.sync()
        valid(held<=graph.task.readings.pending and not held & graph.task.readings.pages.keys(),
              "early_restore")
        valid(k.check_links(graph,verified,check)==prior and sd.render(graph,set(visible),check)==preview,
              "lost_restoration")
        steps[name] = dict(held=sorted(held),pages=sorted(changed),view=rendered,delta=diff)
        print(name,"held",len(held),"pages",len(changed),"routes",rendered["routes"],
              "locations",rendered["positions"],flush=True)
    state[:] = [args.after,retired]
    valid(k.check_links(graph,verified,check)==base and sd.render(graph,active,check)==policy["complete"],
          "original_changed")
    current()
    stats.update(visible=len(visible),attribution=sum(map(len,cards.values())),editions=len(cards))
    result = dict(source=args.after,knowledge=stamp,layout=plan["layout"],cases=all_cases,cards=cards,
                  counts=dict(stats),steps=steps,version=ra.VERSION,rules=ra.rr.rules(),
                  sections=owners,panels=panels,section_counts=group_counts,section_version=sections.VERSION,
                  code=[sha(Path(m)) for m in (__file__,ra.__file__,ui.__file__,sections.__file__,sections.section.__file__)],
                  publication=False,native_write=False,academic_acceptance=None)
    ref = key(result)
    store.put(ref,result)
    valid(fetch(ref)==result,"lost_report")
    print("assessed",ref,dict(stats),flush=True)
    print("sections",sections.totals(owners),flush=True)
    for n in ("2","35","46","4"):
        print(n,group_counts[n],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    safe(lambda:protected("check-support",False,lambda check,store:run(check,store,args)))

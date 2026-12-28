"""Audit source recurrence, the next clause and the last interruption list on the same snapshot."""
from collections import Counter
from pathlib import Path
from argparse import ArgumentParser
from time import monotonic
import resource

from books import shelf_step,compile_book,layout_impact
from contexts.session import protected,safe
from d2_discourse_plan import BASE,desk,key,sha,valid
from d2_scholar_trial import limited


def compare(review,dossier,blocked,check):
    from catalog.services.research import chapter_followups as cf
    book = review.book
    rows = dossier.thread.rows
    page = cf.build(book,dossier,check,disputed=blocked)
    edges = page.links()
    proofs = page.proofs
    direct = {(e["proposal"],e["target_index"]) for e in dossier.links() if e["visibility"]!="chosen"}
    near = set()
    used = {}
    for i,row in enumerate(rows):
        check()
        for uid,role,pid in row["uses"]:
            used.setdefault(uid,set()).add(i)
            if role=="supports":
                near.update((uid,j) for j in range(max(i-2,0),min(i+3,len(rows)))
                            if rows[j]["run"]==row["run"])
    counts = Counter(chapters=1,sentences=len(rows),reviewed=dossier.thread.counts["second"],
                     direct_pairs=len(direct),neighbourhood=len(near))
    new = set()
    for edge in edges:
        check()
        i,j,k = [edge[name+"_index"] for name in ("source","bridge","target")]
        uid = edge["proposal"]
        key_pair = uid,k
        left,bridge,follow = rows[i],rows[j],rows[k]
        valid(key_pair not in near|direct and k==j+1 and bridge["run"]==follow["run"] and
              bridge["ordinal"]+1==follow["ordinal"] and follow["heading"]==bridge["heading"]
              and min(abs(idx-t) for idx in used[uid] for t in (j,k))>2,"not_distant")
        valid(edge["basis"] in {v["ref"]["id"] for v in review.entries[uid]["selected"]
              if v["role"]=="supports" and v["parent"]["id"]==left["original"]},"not_support")
        valid(all(v["original"] not in blocked for v in (left,bridge,follow))
              and not edge["publication_eligible"] and not edge["retrieval_eligible"]
              and edge["meaning"]=="unverified" and not edge["speaker_verified"], "promotion")
        first,second = [proofs[k] for k in edge["match"]]
        marker = proofs[edge["focus"]]
        cf.cq.roles.interval(book,proofs[edge["basis"]],first)
        cf.cq.roles.interval(book,proofs[bridge["original"]],second)
        cf.cq.roles.interval(book,proofs[follow["original"]],marker)
        phrase = "".join(book.verify(first))
        valid(phrase=="".join(book.verify(second)) and len(phrase)>=4,"different_original")
        valid(edge in page.graph.backlinks(marker["id"]) and
              all(edge["id"] in page.graph.affected([off]) for off in edge["refs"]+edge["parents"]),
              "untracked")
        counts.update(edges=1,short=int(len(phrase)==4),cross_section=int(left["run"]!=bridge["run"]),
                      next_unread=int(follow["part"] is None),at_least_ten=int(abs(i-k)>=10))
        counts["kind_"+edge["category"]] += 1
        new.add(key_pair)
    counts.update(pairs=len(new),drafts=len({u for u,_ in new}),targets=len({i for _,i in new}),
                  additional_drafts=len({u for u,_ in new}-{u for u,_ in direct}))
    if edges:
        example = edges[0]
        for entry in (book.snapshot,example["proposal"],example["match"][1],
                      example["focus"],example["id"],rows[example["bridge_index"]]["original"]):
            check()
            after = cf.build(book,dossier,check,disputed=blocked,withdrawn={entry})
            valid(not after or example["id"] not in after.graph.nodes, "survived")
            counts["simulations"] += 1
        valid(page.links()==cf.build(book,dossier,check,disputed=blocked).links(),"unstable")
    cards = list(cf.cards(review,page,"",check))
    for card in cards:
        check()
        valid(all(book.verify(ref) for ref,_ in card["evidence"]), "missing_proofs")
    valid(len(cards)==len(new),"missing_questions")
    return counts,[c["id"] for c in cards]


def run(check,store,args):
    import book_review_desk as ui
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.research import reading_interruptions as gaps,chapter_followups as cf
    from catalog.services.research import reading_alternatives as alt,scan_dependencies as deps, scan_queue
    from books import pass_audit
    watch,budget = limited(store,check)
    fetch = compile_book.fetcher(store)
    audit = fetch(args.audit)
    plan,items,access,receipt,current = shelf_step.prepare(watch,store,args)
    gap_head = desk.last(BASE/gaps.STATUS)
    status = desk.last(BASE/deps.STATUS)
    layout = fetch(plan["layout"])
    old = fetch(plan["knowledge"])
    visible = alt.usable(old,status,layout,deps.VERSION,scan_queue.INDEX)
    valid(gap_head["checkpoint"]==args.audit and audit["program"]==sha(Path(pass_audit.__file__))
          and layout["code"]==layout_impact.programs(),"wrong_rules")
    wanted = gaps.inventory(audit,plan["source"],plan["knowledge"],plan["layout"])
    lex = MentionIndex(vocabulary(set()))
    metrics = Counter()
    tables = {"followups":{},"interruptions":{}}
    start = monotonic()
    snap = ui.latest()
    for n,item in enumerate(items,1):
        check()
        ed = item["edition"]
        part = fetch(receipt["books"][ed])
        active = cf.cq.candidates(part["summary"])
        if not active and n not in wanted:
            continue
        current()
        packets = []
        view = ui.reopen(item,access,part,snap[1]["index"][ed],visible,watch,packets,nominate=True)
        if n in wanted:
            cards = list(gaps.cards(view.book,part,wanted[n],fetch,"",watch))
            valid(len(cards)==len(wanted[n]), "gap_missing")
            tables["interruptions"][ed] = [r["id"] for r in cards]
            metrics.update(interruptions=len(cards))
        if active:
            table = tables["followups"][ed] = []
            indices = []
            for group in cf.cq.dossiers(view,packets,part,fetch,lex,watch):
                observed,names = compare(view,group,layout["cases"],watch)
                indices.append(group.thread.group["id"])
                table.extend(names)
                metrics.update(observed)
                metrics.update(followups=len(names))
                del group
            valid(indices==[r["id"] for r in active] and len(set(table))==len(table),"group_lost")
            print("edition",n,"chapters",len(indices),"cards",len(table),flush=True)
        del view,packets
        budget.measure(0,"chapter-followups")
    current()
    valid(lex.fingerprint==MentionIndex(vocabulary(set())).fingerprint and
          desk.last(BASE/gaps.STATUS)==gap_head and snap==ui.latest(), "changed_scope")
    result = dict(source=plan["source"],knowledge=plan["knowledge"],layout=plan["layout"],
                  audit=args.audit,vocabulary=lex.fingerprint,counts=dict(metrics),tables=tables,
                  program=[sha(Path(p.__file__)) for p in (ui,cf,gaps,cf.echoes,cf.cq)],
                  audit_code=sha(Path(__file__)),publication=False,academic_acceptance=None,
                  seconds=round(monotonic()-start,2),rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20,2))
    stamp = key(result)
    store.put(stamp,result)
    valid(fetch(stamp)==result,"lost_record")
    print("compared",stamp,result["counts"],result["seconds"],result["rss_mib"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--after",required=True)
    cli.add_argument("--audit",required=True)
    args = cli.parse_args()
    args.resume = None
    safe(lambda:protected("followups",False,lambda check,store:run(check,store,args)))

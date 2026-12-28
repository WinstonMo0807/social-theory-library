"""Look up only new second readings. Keep the old 161-unit chapter table intact."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from time import monotonic,sleep

from d2_ordered_wiki import guarded,key,safe,sha,sources,valid
from d2_chapter_budget import ChapterBudget
from resource_cycle import host


def build(check,store,batches):
    import chapter_thread_desk as ui
    import chapter_lookup_desk as desk
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.retrieval import chapter_lookups as look
    budget=ChapterBudget(store,host.sample)
    start=monotonic()
    completed=0
    def watch():
        check()
        if monotonic()>=budget.next_sample:
            budget.measure(completed,"lookup")
    watch()
    items,access,docs,stages,preview,_,_,fresh=sources(watch)
    current=stages[-1]
    prior=stages[-2]
    words=MentionIndex(vocabulary(set()))
    head,base=desk.catalog(prior,ui.ui.last(ui.ui.CHECKED),words)
    valid(base and len(items)==58,"missing_base")
    def stable():
        watch()
        fresh()
        valid(ui.ui.last(desk.LOG)==head,"new_baseline")

    def inputs(ed):
        queue=ui.artifact(current[3]["index"][ed]["queue"])
        atlas=ui.artifact(queue["atlas"])
        valid(docs[ed]["atlas"]==queue["atlas"],"new_atlas")
        return atlas,queue

    added=[]
    for item in items:
        ed=item["edition"]
        if ed not in current[2]["books"]:
            continue
        old=prior[2]["books"].get(ed,{}).get("bindings",[])
        new=current[2]["books"][ed]["bindings"]
        valid(new[:len(old)]==old,"non_append")
        if len(new)==len(old):
            continue
        stable()
        book=ui.authorized_volume(item,access,watch)
        records,_=ui.ui.rebuild(book,docs[ed],current,watch)
        extra=records[len(old):]
        valid([r["id"] for r in extra]==[r[-1] for r in new[len(old):]],"wrong_slice")
        view=look.literal.oc.project(book,extra)
        added.extend(look.origins(book,*inputs(ed),extra,view))
    index=look.Index(added,words.entries.values())
    valid(index.origins and len(index.origins)+base["counts"]["proposals"]==
          current[2]["counts"]["proposals"],"missing_increment")
    spec=dict(base=head["checkpoint"],preview=preview,code=sha(Path(__file__)),
              units=sorted(index.origins),lexicon=words.fingerprint,protocol=look.VERSION)
    print("new",len(added),"forms",len(index.postings),"base",base["counts"]["proposals"],flush=True)

    def compile_one(item,atlas,queue):
        book=ui.authorized_volume(item,access,watch)
        plan=book.plan(watch,780)
        table=look.scan(book,plan,atlas,queue,index,watch)
        matches=list(look.rebound(book,plan,atlas,queue,index,table,watch))
        graph=look.graph(index,book,matches)
        origins=set()
        targets=set()
        locations=Counter()
        signals=Counter()
        counts=Counter()
        for node,points in matches:
            valid(node["id"] in graph.nodes and node in graph.backlinks(node["target"]) and
                  node in graph.backlinks(node["parents"][0]),"lost_link")
            origins.add(node["origin"])
            targets.add(node["target"])
            locations[node["direction"]]+=1
            signals[node["cue"]]+=1
            counts.update(paths=1,cross_page=int(len(points["line"]["segments"])>1),
                          listed=int(node["listed"]))
        valid(len(matches)==sum(map(len,table["by_origin"].values())),"lost_match")
        if matches:
            node=matches[0][0]
            for dep in [node["target"],node["parents"][0]]:
                held=look.graph(index,book,matches,withdrawn=[dep])
                valid(node["id"] not in held.nodes and
                      held.nodes.keys()==graph.nodes.keys()-graph.affected([dep]),"wrong_hold")
                counts["holds"]+=1
        return dict(table=table,counts=dict(counts),origins=sorted(origins),targets=len(targets),
                    locations=dict(locations),cues=dict(signals),graph=key([n["id"] for n,_ in matches]))

    books={}
    totals=Counter()
    places=Counter()
    cues=Counter()
    used=set()
    created=0
    for ordinal,item in enumerate(items,1):
        stable()
        ed=item["edition"]
        prev=base["books"][ed]
        handle=key([spec,ed,prev["table"],current[3]["index"][ed]["queue"]])
        saved=store.get(handle)
        if saved is None:
            if created>=batches*4:
                print("incomplete",completed,"new",created,flush=True)
                return
            created+=1
        atlas,queue=inputs(ed)
        result=store.step("chapter-delta",handle,lambda:compile_one(item,atlas,queue),stable)
        data=result["table"]
        valid(data["snapshot"]==prev["snapshot"]==queue["snapshot"] and
              data["atlas"]==queue["atlas"] and data["counts"]["lines"]==queue["counts"]["lines"]
              and ui.artifact(handle,key(result))==result,"different_table")
        books[ed]=[handle,key(result)]
        totals.update(result["counts"])
        totals.update(lines=data["counts"]["lines"],targets=result["targets"],books=1)
        used.update(result["origins"])
        places.update(result["locations"])
        cues.update(result["cues"])
        completed=ordinal
        if not ordinal%4 or ordinal==len(items):
            watch()
            print("through",ordinal,"new",created,"lines",totals["lines"],"links",totals["paths"],
                  "swap_delta_mib",round((budget.previous["swap"]-budget.baseline)/2**20,1),
                  "elapsed",round(monotonic()-start,1),flush=True)
            sleep(.5)
    stable()
    valid(books.keys()==base["books"].keys() and totals["lines"]==base["counts"]["lines"] and
          used<=index.origins.keys() and words.fingerprint==MentionIndex(vocabulary(set())).fingerprint
          and sha(Path(__file__))==spec["code"],"changed_scope")
    totals.update(proposals=len(added),origins=len(used))
    report=dict(state="private_locations",inputs=spec,books=books,counts=dict(totals),
                locations=dict(places),cues=dict(cues),expert_judgment=None)
    stamp=key(report)
    store.put(stamp,report)
    stable()
    valid(ui.artifact(stamp)==report,"missing_report")
    print("complete",stamp,dict(totals),dict(places),dict(cues),flush=True)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--batches",type=int,choices=range(16),default=1)
    opts=parser.parse_args()
    safe(lambda:guarded("chapter-delta",lambda check,store:build(check,store,opts.batches)))

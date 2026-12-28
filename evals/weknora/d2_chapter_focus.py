"""Inspect the exact new chapter matches in their own punctuation context. No ranking labels."""
from collections import Counter,defaultdict
from pathlib import Path
from time import monotonic,sleep

from d2_ordered_wiki import guarded,safe,key,sha,sources,valid
from d2_chapter_budget import ChapterBudget
from resource_cycle import host


def run(check,store):
    import chapter_lookup_desk as desk
    import chapter_thread_desk as ui
    from catalog.services.academic_links import MentionIndex,vocabulary
    from catalog.services.retrieval import chapter_supplement as extra
    from catalog.services.retrieval import chapter_lookups as look
    budget=ChapterBudget(store,host.sample)
    done=0
    def watch():
        check()
        if monotonic()>=budget.next_sample:
            budget.measure(done,"focus")
    watch()
    items,access,docs,stages,preview,_,_,fresh=sources(watch)
    state=stages[-1]
    words=MentionIndex(vocabulary(set()))
    head,base=desk.catalog(stages[-2],ui.ui.last(ui.ui.CHECKED),words)
    delta=desk.supplement(head,base,dict(checkpoint=preview),state,words)
    uids=set(delta["inputs"]["units"])
    old=stages[-2][2]["books"]
    seeds=[]
    def load(ed):
        queue=ui.artifact(state[3]["index"][ed]["queue"])
        return ui.artifact(queue["atlas"]),queue
    for item in items:
        ed=item["edition"]
        if ed not in state[2]["books"] or old.get(ed,{}).get("bindings")==state[2]["books"][ed]["bindings"]:
            continue
        book=ui.authorized_volume(item,access,watch)
        records,view=ui.ui.rebuild(book,docs[ed],state,watch)
        seeds.extend(s for s in look.origins(book,*load(ed),records,view) if s.unit["id"] in uids)
    index=look.Index(seeds,words.entries.values())
    valid(index.origins.keys()==uids,"incomplete_source")
    def code():
        return {p.name:sha(p) for p in (Path(__file__),Path(extra.__file__),Path(extra.roles.__file__),
                                       Path(look.__file__),Path(desk.__file__))}
    spec=dict(delta=desk.SUPPLEMENT,code=code(),protocol=extra.VERSION)
    def evaluate(item,saved):
        ed=item["edition"]
        book=ui.authorized_volume(item,access,watch)
        data=ui.artifact(*saved)
        matches=list(look.rebound(book,book.plan(watch,780),*load(ed),index,data["table"],watch))
        valid(key([node["id"] for node,_ in matches])==data["graph"],"changed_input")
        groups=defaultdict(list)
        accepted=set()
        nearby=set()
        stats=Counter()
        counts=Counter()
        for node,refs in matches:
            groups[node["origin"],node["target"]].append((node,refs))
        for (uid,_),rows in groups.items():
            near,same,focused=extra.neighborhood(index.origins[uid],book,rows)
            n=rows[0][0]
            stats.update(groups=1,signals=len(rows),same_clause=int(bool(same)),
                         both=int(bool(same and near)),listed_close=int(bool(same and n["listed"])))
            detail=(near,same,focused)
            valid(extra.include("all",detail) and extra.include("same_clause",detail)==bool(same)
                  and extra.include("focused",detail)==focused,"changed_filter")
            if same:
                nearby.add(uid)
            if focused:
                accepted.add(uid)
                stats.update(focused=1,across=int(n["direction"]=="across"))
                counts.update(same)
        return dict(stats=dict(stats),cues=dict(counts),accepted=sorted(accepted),nearby=sorted(nearby))
    all_stats=Counter()
    categories=Counter()
    used=set()
    nearby=set()
    by_book=[]
    for item in items:
        fresh()
        watch()
        saved=delta["books"][item["edition"]]
        handle=key([spec,saved])
        row=store.step("chapter-focus",handle,lambda:evaluate(item,saved),watch)
        valid(ui.artifact(handle,key(row))==row,"unreadable")
        all_stats.update(row["stats"])
        categories.update(row["cues"])
        used.update(row["accepted"])
        nearby.update(row["nearby"])
        by_book.append([handle,key(row)])
        done+=1
        if done%4==0:
            print(done,all_stats["groups"],all_stats["focused"],flush=True)
            sleep(.4)
    fresh()
    valid(done==58 and all_stats["signals"]==delta["counts"]["paths"] and spec["code"]==code()
          and words.fingerprint==MentionIndex(vocabulary(set())).fingerprint,"drift")
    valid(used<=nearby<=uids,"not_nested")
    all_stats.update(origins=len(used),nearby_origins=len(nearby),
                     editions=sum(bool(store.get(k)["accepted"]) for k,d in by_book))
    result=dict(inputs=spec,books=by_book,counts=dict(all_stats),cues=dict(categories),expert_judgment=None)
    stamp=key(result)
    store.put(stamp,result)
    valid(ui.artifact(stamp)==result,"not_saved")
    print(stamp,dict(all_stats),dict(categories),flush=True)


if __name__=="__main__":
    safe(lambda:guarded("chapter-focus",run))

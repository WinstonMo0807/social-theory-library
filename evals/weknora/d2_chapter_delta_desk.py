"""Audit both chapter batches and actually read their single and paired Mac responses."""
from collections import Counter,defaultdict
from pathlib import Path
from d2_ordered_wiki import sources, guarded, safe, key, sha, valid
from d2_chapter_budget import ChapterBudget
from resource_cycle import host


def audit(check,store,focus):
    from django.contrib.auth import get_user_model
    from catalog.services.academic_links import MentionIndex,vocabulary
    import chapter_thread_desk as ui
    import chapter_lookup_desk as desk
    import sequence_desk
    budget=ChapterBudget(store,host.sample)
    budget.measure(0,"start")
    items,access,docs,stages,preview,_,_,fresh=sources(check)
    current=stages[-1]
    words=MentionIndex(vocabulary(set()))
    head,base=desk.catalog(stages[-2],ui.ui.last(ui.ui.CHECKED),words)
    delta=desk.supplement(head,base,dict(checkpoint=preview),current,words)
    spec=delta["inputs"]
    source=Path(__file__).with_name("d2_chapter_delta.py")
    valid(spec["code"]==sha(source),"wrong_code")
    metrics=Counter()
    origins=Counter()
    coverage=defaultdict(set)
    frequency=Counter()
    extra_ids=set(spec["units"])
    def positions(table):
        return {(h["run"],h["n"]) for rows in table["by_origin"].values() for h in rows}
    for i,item in enumerate(items):
        check()
        ed=item["edition"]
        prior=ui.artifact(*base["books"][ed]["table"])["table"]
        extra=ui.artifact(*delta["books"][ed])["table"]
        combined=desk.extra.combine(prior,extra,spec["units"])
        old=positions(prior)
        added=positions(extra)
        metrics.update(volumes=1,targets=len(old|added),unique_new=len(added-old),common=len(old&added),
                       total=sum(len(r) for r in combined["by_origin"].values()))
        for start,rows in extra["by_origin"].items():
            origins[start]+=len(rows)
            for row in rows:
                uid=row["unit"]
                frequency[uid]+=1
                coverage[row["kind"]].add(uid)
                coverage[row["location"]].add(uid)
                metrics["short_unlisted"]+=int(not row["listed"] and row["span"][2]<=4)
        if not i%8:
            budget.measure(i,"read")
    valid(metrics["total"]==base["counts"]["paths"]+delta["counts"]["paths"] and
          metrics["targets"]==base["counts"]["targets"]+metrics["unique_new"],"lost_path")
    origin,=origins
    full=ui.artifact(focus)
    valid(full["inputs"]["delta"]==desk.SUPPLEMENT and len(full["books"])==len(items)
          and full["inputs"]["protocol"]==desk.extra.VERSION,"changed_focus")
    for filename,expected in full["inputs"]["code"].items():
        valid(any(p.is_file() and sha(p)==expected for p in
                  (base_dir/filename for base_dir in [Path(__file__).parent,Path(desk.__file__).parent,
                                                     Path(desk.extra.__file__).parent])),"changed_implementation")
    # Choose an edition with known eligible links to exercise both filters.
    # This checks delivery only and is not a test of relevance.
    sample=[(i["edition"],ui.artifact(*ptr)["stats"]) for i,ptr in zip(items,full["books"],strict=True)
            if i["edition"] not in current[2]["books"]]
    other,counts=max(sample,key=lambda row:row[1].get("focused",0))
    valid(counts["focused"] and counts["groups"]>6,"no_control_pair")
    seen={i["edition"]:i for i in items if i["edition"] in (origin,other)}
    books={ed:ui.authorized_volume(item,access,check) for ed,item in seen.items()}
    book=books[origin]
    records,view=ui.ui.rebuild(book,docs[origin],current,check)
    queue=ui.artifact(current[3]["index"][origin]["queue"])
    entries=list(desk.look.origins(book,ui.artifact(queue["atlas"]),queue,records,view))
    missing=[e for e in entries if e.unit["id"] in extra_ids-frequency.keys()]
    valid(len(missing)==len(extra_ids)-len(frequency),"lost_draft")
    for entry in missing:
        index=desk.look.Index([entry],words.entries.values())
        metrics["no_search_form" if not index.postings else "no_selected_location"]+=1

    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    def request(scope,text="#新增",user=admin,**kw):
        fresh()
        budget.measure(metrics["requests"],"request")
        metrics["requests"]+=1
        return sequence_desk.open_sequence(user,dict(discourse=True,view="sequence",section="continuous",
            mode="chapter_lookups",editions=scope,query=text,**kw))
    def verify(data,eds):
        valid(0<len(data["blocks"])<=6,"empty_response")
        for block in data["blocks"]:
            valid("本次新增的是出发稿" in block["text"] and "待核" in block["kind"],"mixed")
            valid({p["edition"] for p in block["proofs"]}==set(eds),"wrong_scope")
            text=defaultdict(str)
            for p in block["proofs"]:
                ed=p["edition"]
                page=books[ed].pages[p["page"]-1]
                valid(page.text[p["start"]:p["end"]]==p["exact"],"changed_text")
                text[p["role"]]+=p["exact"]
                metrics["pieces"]+=1
            valid(text["出发原词"] and text["出发原词"]==text["相同写法"],"different_word")
            metrics["cards"]+=1
        return {b["id"] for b in data["blocks"]}
    verify(request([origin]),[origin])
    pair=[origin,other]
    first=request(pair)
    ids=verify(first,pair)
    cursor=[first["cursor"][k] for k in ("ordinal","edition","stamp")]
    valid(not ids.intersection(verify(request(pair,cursor=cursor),pair)),"duplicate_page")
    valid(not request([other])["blocks"],"unrelated_source")
    for level,field,label in (("#同分句","same_clause","另处 · 与原词同分句的提示有"),
                              ("#近读","focused","近读 · ")):
        reply=request(pair,text="#新增 "+level)
        subset=verify(reply,pair)
        valid(len(subset)==min(6,counts[field]) and all(label in b["text"] for b in reply["blocks"]),
              "moved_filter")
        metrics["visible_"+field]=len(subset)
    combined=request(pair,text="")
    valid(combined["blocks"] and all({p["edition"] for p in b["proofs"]}==set(pair)
          for b in combined["blocks"]),"lost_browse")
    metrics["combined"]=len(combined["blocks"])
    for args,kw,error in ((pair,dict(user=reader),PermissionError),(pair,dict(cursor=cursor,text=""),ValueError),
                          ([origin],dict(cursor=cursor),ValueError),(pair,dict(decision={}),ValueError)):
        try:
            request(args,**kw)
        except error as exc:
            valid(isinstance(exc,PermissionError) or str(exc) in {"stale_cursor","request"},"different_denial")
            metrics["denied"]+=1
        else:
            raise ValueError("accepted")
    fresh()
    files=[Path(m.__file__) for m in (ui.ui,desk,desk.extra,sequence_desk)]+[Path(__file__),source]
    report=dict(delta=desk.SUPPLEMENT,focus=focus,counts=dict(metrics),coverage={k:len(v) for k,v in coverage.items()},
                max_leads=max(frequency.values()),code={p.name:sha(p) for p in files},expert_judgment=None)
    stamp=key(report)
    store.put(stamp,report)
    valid(ui.artifact(stamp)==report,"lost_result")
    print(stamp,dict(metrics),report["coverage"],report["max_leads"],flush=True)


if __name__=="__main__":
    from argparse import ArgumentParser
    parser=ArgumentParser()
    parser.add_argument("--focus",required=True)
    args=parser.parse_args()
    safe(lambda:guarded("chapter-delta-desk",lambda check,store:audit(check,store,args.focus)))

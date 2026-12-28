"""Audit new reading positions, coverage and candidate cost apart from model agreement."""
from argparse import ArgumentParser
from collections import Counter
from unicodedata import normalize
from time import sleep

from d2_chapter_dialogue import OUT, INVENTORY, BATCH, MODEL, batch, guarded, safe, locked, valid, key, freeze, volumes
from d2_chapter_sequence import baseline, shelf, fetch


def compact(text):
    return "".join(c for c in normalize("NFKC",text).casefold() if c.isalnum())


def read(check,store,args):
    from django.contrib.auth import get_user_model
    from reading.academic_reference import research_reference
    from reading import research

    study=locked(OUT/"dialogue-plan.json",args.plan)
    outcomes=locked(OUT/"dialogue-results.json",args.results)
    info,spec=batch(INVENTORY,BATCH)
    results=locked(OUT/(BATCH+".json"),args.roles)
    old,guide=baseline()
    valid(outcomes["plan"]==args.plan and study["readings"]==args.roles
          and study["batch"]==results["batch"]==BATCH, "seals")
    reader=get_user_model().objects.get(username="stl-test-reader",is_active=True,is_staff=False)
    stats,selected,postings,stamps=Counter(),Counter(),Counter(),{}
    items,_,current=shelf(check)
    counts=Counter()
    for n,item in enumerate(items,1):
        check()
        ed=item["edition"]
        origin=old["editions"].get(ed,guide["editions"][ed])
        prior=fetch(store,origin["ledger"])
        now=fetch(store,results["visits"][ed]) if ed in results["visits"] else prior
        atlas=fetch(store,info["books"][ed]["atlas"])
        valid(now["snapshot"]==prior["snapshot"]==atlas["snapshot"] and
              set(map(tuple,prior["visited"]))<=set(map(tuple,now["visited"])),"lost_history")
        counts.update(now["counts"])
        seen=set(dict(now["visited"]))
        for unit in fetch(store,info["books"][ed]["units"]):
            windows=set(range(unit["first"],unit["stop"]))
            blank={i for j in unit["runs"] for i in atlas["runs"][j]["empty"]}
            todo=windows-seen-blank
            valid(not seen&blank,"empty_visited")
            if windows&seen:
                stats.update(["partial" if todo else "all_windows"])
            else:
                stats["untouched"]+=1
            stats["todo"]+=len(todo)
    current()
    valid(dict(counts)==results["total"] and stats["todo"]==counts["unread"],"stale_count")
    for n,book,lines,pairs,current,logic in volumes(check,store,args.roles):
        ed=book.source["edition"]
        reader.refresh_from_db()
        valid(reader.is_active and not reader.is_staff,"reader")
        old_slots=dict(fetch(store,old["editions"][ed]["ledger"])["visited"])
        texts=[]
        for i,line in enumerate(lines):
            if not i%32:
                check()
            parts=book.verify(line.row.proof)
            texts.append("".join(parts))
            if len(parts)<2:
                continue
            stats["cross_page"]+=1
            # Skip only the previous continuous range with an existing reader receipt.
            if set(line.row.windows)<=old_slots.keys():
                stats["cross_old"]+=1
                continue
            current()
            compact_ref=research_reference(reader,book,line.row.proof)["reference"]
            resolved=research.resolve_reference(compact_ref,research.citation_reader(reader),strict=True)
            valid(resolved["quote"]=="\n".join(parts) and resolved["source_status"]=="available"
                  and research.compact_reference(resolved)==compact_ref, "cross_page_readback")
            stats["cross_reopened"]+=1
        candidates=study["books"][str(n)]
        valid(key(pairs)==candidates["candidates"], "leads")
        used=set()
        decisions=[]
        for k,pair in enumerate(pairs):
            if not k%32:
                check()
            a,b=pair["positions"]
            left,right=lines[a],lines[b]
            equal=compact(texts[a])==compact(texts[b])
            gap=right.row.proof["segments"][0]["page_number"]-left.row.proof["segments"][-1]["page_number"]
            valid(a<b and not set(left.row.windows)&set(right.row.windows),"nonlocal")
            postings.update(pairs=1,same_text=int(equal),different_pages=int(gap>0),
                            same_page=int(gap==0),ten_pages=int(gap>=10))
            used.update([a,b])
            if pair["id"] not in candidates["selected"]:
                continue
            handle=candidates["selected"][pair["id"]]
            raw=store.get(handle)
            result=logic.bind(book,left,right,MODEL,raw)
            valid([key(raw),key(result)]==outcomes["entries"][handle],"decision")
            decisions.append(result)
            selected.update(cases=1,same_text=int(equal),different_pages=int(gap>0),ten_pages=int(gap>=10))
            reply=raw["reply"]
            selected.update(unknown_predicate=int(reply["关系"]=="无法判断"),
                            unknown_direction=int(reply["方向"]=="无法判断"),
                            both_clauses=int("无" not in (reply["甲据"],reply["乙据"])),
                            both_glosses=int(bool(reply["甲意"].strip() and reply["乙意"].strip())),
                            with_reason=int(bool(reply["理由"].strip())),
                            open_item=int(bool(reply["待核"].strip())))
            if result["status"]=="candidate":
                parts=["".join(book.verify(v["evidence"][0]["ref"])) for v in result["nodes"]]
                selected.update(proposed=1,equal_selected=int(compact(parts[0])==compact(parts[1])),
                                short_selected=int(any(len(compact(t))<4 for t in parts)))
        view=logic.notebook(book,decisions)
        valid(key(view.dependency_map())==outcomes["books"][str(n)],"graph")
        stamps[str(n)]=key([sorted(used),view.dependency_map()])
        postings.update(unique_lines=len(used))
        print("through",n,stats["cross_reopened"],flush=True)
        current()
        sleep(.35)
    current()
    valid(stats["cross_page"]==study["counts"]["cross_page"] and stats["cross_old"]==33 and
          selected["cases"]==study["counts"]["selected"] and postings["pairs"]==study["counts"]["pairs"],
          "missing")
    data=dict(source=args.results,stats=dict(stats),selected=dict(selected),postings=dict(postings),
              stamps=stamps,state="review_only")
    print("audit",freeze(OUT/"coverage.json",data),dict(stats),dict(selected),dict(postings),flush=True)


if __name__=="__main__":
    p=ArgumentParser()
    for name in ("roles","plan","results"):
        p.add_argument(name)
    args=p.parse_args()
    safe(lambda:guarded("chapter-evidence",lambda check,store:read(check,store,args)))

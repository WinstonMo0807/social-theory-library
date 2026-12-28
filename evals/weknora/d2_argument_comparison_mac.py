"""Reconcile grouped machine drafts with separate review records and revised pages, read-only."""
from collections import Counter
import os
from pathlib import Path
from unittest.mock import patch


def exercise(root,view,inspect,deny,eds,reader,targets,check):
    from django.contrib.auth import get_user_model
    from catalog.services.academic_reading import ensure
    ensure(Path(view.compare.__file__).resolve().is_relative_to(root),"wrong_bundle")
    admin=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    manifest=view.read("discourse-1/chapter-catalog.json",view.MANIFEST)["editions"]
    statuses,books=view.allowed(admin,manifest,eds)
    old=view.current()
    fresh=view.increment(old)
    ensure(fresh and fresh[0]["checkpoint"]==os.environ["COMPARE_CHECKPOINT"],"expired")
    head,reviewed=view.review_head(old[0],old[2])
    mode="argument_compare"
    ensure({s["id"] for s in inspect([],mode=mode)["shelf"]}==set(eds)==fresh[2]["books"].keys(),"shelf")
    deny(eds[:1],reader,mode=mode)
    deny(eds[:3],mode=mode)
    deny(eds[:1]*2,mode=mode)
    deny(eds[:1],mode=mode,decision={})
    deny(targets[:1],mode=mode)
    counts=Counter()
    moves=Counter()

    def scan(selected,kind=mode,query=""):
        items={}
        req=dict(mode=kind,query=query)
        for _ in range(256):
            result=inspect(selected,**req)
            ensure(kind!=mode or len(result["blocks"])<=1,"group_size")
            for block in result["blocks"]:
                ensure(block["id"] not in items and block["proofs"],"unstable")
                items[block["id"]]=block
            token=result["cursor"]
            if not token:
                return items
            req["cursor"]=[token[k] for k in ("ordinal","edition","stamp")]
            if kind==mode and not counts["cursor"]:
                deny(selected,mode=mode,query="另查",cursor=req["cursor"])
                deny(selected,mode="unit_reviews",cursor=req["cursor"])
                deny(eds[:2],mode=mode,cursor=req["cursor"])
                counts.update(cursor=1)
        raise ValueError("unbounded")

    target=set()
    for ed in eds:
        book=view.authorized_volume(books[ed],statuses,check)
        records,notes=view.rebuild(book,manifest[ed],fresh,check)
        opinions=view.review.reopen(book,records,reviewed["books"][ed]["bindings"],
                                    reviewed["model"],view.artifact,check)
        queue=view.artifact(fresh[3]["index"][ed]["queue"])
        atlas=view.artifact(queue["atlas"])
        args=book,book.plan(check,780),atlas,queue,records,notes,opinions,check
        observed=scan([ed])
        old_cards=scan([ed],"unit_reviews")
        ensure(old_cards.keys()==opinions.keys(),"missing_old")
        counts.update(prior_segments=sum(len(v["proofs"]) for v in old_cards.values()))
        # A notebook also stores evidence and edges. Only proposals have paired opinions.
        pending={e["unit"]["id"] for r in records for e in r["entries"]}
        ensure(len(pending)==fresh[2]["books"][ed]["counts"]["proposals"] and
               pending<=notes.notes.keys(),"lost_proposals")
        original={r["id"]:r for r in records}
        for data,refs,near in view.compare.passages(*args):
            check()
            record=original[data["record"]]
            card=observed.pop(data["id"])
            proofs=card["proofs"]
            props=data["proposals"]
            ensure(props.keys()<=pending and "尚待核实" in card["kind"] and
                   not any(data[k] for k in ("publication_eligible","retrieval_eligible","speaker_verified")),
                   "unexpected_status")
            pending.difference_update(props)
            counts.update(groups=1,segments=len(proofs),claims=len(props),clauses=len(data["clauses"]),
                          sentences=len(data["sentences"]),shared=len(data["shared"]),context=len(near))
            if props.keys()<=opinions.keys():
                counts.update(grouped_segments=len(proofs),grouped_claims=len(props))
            for key in data["sentences"]:
                parts=[k for k in data["clauses"] if data["parents"][k]==key]
                full="".join(book.verify(refs[key]))
                split="".join("".join(book.verify(refs[k])) for k in parts)
                ensure("".join(split.split())=="".join(full.split()),"lost_words")
            order=[k for i,k in near if i<0]+data["clauses"]+[k for i,k in near if i>0]
            want=[(s["page_number"],s["start"],s["end"]) for k in order for s in refs[k]["segments"]]
            got=[(p["page"],p["start"],p["end"]) for p in proofs]
            ensure(got==want and len(set(want))==len(want),"wrong_order")
            counts.update(cross=sum(len(refs[k]["segments"])>1 for k in order))
            for n,entry in enumerate(record["entries"],1):
                uid=entry["unit"]["id"]
                row=props[uid]
                moves[row["movement"]]+=1
                ensure(f"稿 {n} · "+entry["unit"]["question"] in card["text"] and
                       entry["unit"]["statement"] in card["text"] and view.MOVES[row["movement"]] in card["text"]
                       and set(row["before"])=={p["ref"]["id"] for p in entry["selected"] if p["role"]=="supports"},
                       "lost_draft")
                if uid not in opinions:
                    ensure(row["after"] is None and row["movement"]=="unchecked","false_review")
                    continue
                second=opinions[uid]
                after=[p["ref"]["id"] for p in second["rows"] if p["role"]=="supports"]
                ensure(after==row["after"] and second["id"]==row["review"],"shifted_review")
                if not set(row["before"]).intersection(after):
                    target.add(data["id"])
                    counts.update(moved=1)
                off,_=view.compare.compare(book,record,notes,opinions,[second["id"]])
                ensure(off["proposals"][uid]["movement"]=="unchecked" and
                       all(off["proposals"][k]==v for k,v in props.items() if k!=uid),"withdrawal")
                counts.update(restored=1)
            ensure(view.compare.compare(book,record,notes,opinions,[book.source["rev"]]) is None and
                   view.compare.compare(book,record,notes,opinions)[0]==data,"bad_revision")
        ensure(not observed and not pending,"incomplete")
    filtered=set()
    for pair in (eds[:2],eds[2:]):
        filtered.update(scan(pair,query="原依据全部改判"))
    ensure(filtered==target and counts["moved"]==19 and counts["grouped_claims"]==counts["restored"]==82
           and counts["claims"]==fresh[2]["counts"]["proposals"],"pinned_distribution")
    last=view.last
    with patch.object(view,"last",side_effect=lambda p:{} if p==view.REVIEW_LOG else last(p)):
        sample=inspect(eds[:1],mode=mode)
        ensure("未找到对应复读" in sample["message"] and "待复读" in sample["blocks"][0]["text"],
               "missing_review")
    with patch.object(view,"last",side_effect=lambda p:{} if p==view.CHECKED else last(p)):
        sample=inspect(eds[:1],mode=mode,query="待复读")
        ensure(not sample["blocks"],"unchecked_increment")
    return dict(candidate=fresh[0]["checkpoint"],review=head["checkpoint"],counts=dict(counts),
                groups_with_moves=len(target),changes=dict(moves))

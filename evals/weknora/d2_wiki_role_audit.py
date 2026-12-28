"""Index original sentences once for comparison with all their proposed uses. No grading."""
from collections import Counter, defaultdict
from pathlib import Path

from d2_discourse_plan import guarded, key, safe, sha, valid
from d2_ordered_wiki import sources
from d2_work import SHA

VERSION="wiki-review-inputs-2"


def desk_check(check,editions,expected,missing):
    import sequence_desk as desk
    from django.contrib.auth import get_user_model
    users=get_user_model().objects.filter(is_active=True)
    admin=users.get(username="stl-test-admin")
    reader=users.get(username="stl-test-reader")
    stats=Counter()
    def call(eds,user=admin,**extra):
        check()
        request=dict(discourse=True,view="sequence",section="continuous",mode="units",editions=eds,query="#核引")
        return desk.open_sequence(user,dict(request,**extra))
    def denied(error,*args,user=admin,**kw):
        try:
            call(*args,user=user,**kw)
        except (PermissionError,ValueError) as exc:
            valid((error=="permission" and isinstance(exc,PermissionError)) or str(exc)==error,"wrong_denial")
            stats["declined"]+=1
        else:
            raise ValueError("admitted")
    opening=call([])
    valid({e["id"] for e in opening["shelf"]}==set(editions) and not opening["blocks"],"desk_scope")
    denied("permission",editions[:1],user=reader)
    denied("request",editions[:3])
    denied("request",editions[:1],decision={})
    denied("not_compiled",[missing])
    for start in range(0,len(editions),2):
        pair=editions[start:start+2]
        ordered=[stamp for ed in sorted(pair) for stamp in expected[ed]]
        seen=[]
        cursor=None
        while True:
            out=call(pair,cursor=cursor)
            stats["batches"]+=1
            valid(len(out["blocks"])<=6,"batch_overflow")
            for block in out["blocks"]:
                valid({p["edition"] for p in block["proofs"]}<=set(pair),"out_of_scope")
                seen.append(key(block))
            if not out["cursor"]:
                break
            cursor=[out["cursor"][k] for k in ("ordinal","edition","stamp")]
            valid(out["blocks"] and len(seen)<=len(ordered),"stuck")
            if stats["batches"]==1:
                denied("stale_cursor",pair,cursor=cursor,query="")
                denied("stale_cursor",pair[:1],cursor=cursor)
        valid(seen==ordered and len(set(seen))==len(seen),"lost_card")
        stats["cards"]+=len(seen)
        print("desk",start,len(seen),flush=True)
    return dict(stats)


def counts(rows):
    metrics=Counter()
    flagged=set()
    empty=set()
    all_ids=set()
    for row in rows.values():
        uses=row["uses"]
        metrics["sources"]+=1
        metrics["multiple_units"]+=int(len(uses)>1)
        labels=set()
        caution=row["label"] in ("限定","异议","自我修正")
        metrics["initial_caution"]+=int(caution)
        for uid,unit in uses.items():
            all_ids.add(uid)
            if unit["missing_scope"]:
                empty.add(uid)
            if unit["revisit"]:
                flagged.add(uid)
            roles=[r for _,r in unit["uses"]]
            labels.update(roles)
            if roles:
                metrics["clause_assignments"]+=len(roles)
                metrics["only_supports"]+=int(caution and set(roles)=={"supports"})
            if unit["revisit"] and not roles:
                metrics["unassigned_revisit_pairs"]+=1
        metrics["mixed_roles"]+=int(len(labels)>1)
        metrics["only_supports_sentences"]+=int(caution and labels=={"supports"})
        metrics["no_use_caution"]+=int(caution and not labels)
        metrics["source_revisit"]+=int(any(d["revisit"] for d in uses.values()))
    metrics.update(drafts=len(all_ids),missing_scope=len(empty),revisit=len(flagged),both=len(empty&flagged))
    return metrics


def coordinates(ref):
    return tuple((s["page_number"],i) for s in ref["segments"] for i in range(s["start"],s["end"]))


def check_gaps(book,records,rows,checks,check):
    """Independent page/character sets, without the desk's interval merge or substring search."""
    from catalog.services.retrieval import review_cues as cues
    for record in records:
        check()
        active={r["id"] for r in record["coverage"]}
        for parent in record["context"]:
            mid=parent["id"]
            if mid not in active:
                continue
            text="".join(book.verify(parent))
            source=coordinates(parent)
            first=set(cues.offsets(text))
            marks=set(cues.selection_offsets(text))
            valid(first<=marks,"lost_old_cue")
            for k,patterns in cues.cues.RULES.items():
                if k in cues.LABELS:
                    for pattern in patterns:
                        for m in pattern.finditer(text):
                            valid(any(k==kind and a<m.end() and m.start()<b for kind,a,b in marks),"missed_cue")
            checks.update(lines=1,initial=len(first),additional=len(marks-first),changed=int(first!=marks))
            for entry in record["entries"]:
                uid=entry["unit"]["id"]
                selected={c for p in entry["selected"] if p["parent"]==parent for c in coordinates(p["ref"])}
                actual=rows.get(mid,{}).get("uses",{}).get(uid,{}).get("gaps",[])
                if not selected:
                    valid(not actual,"unselected")
                    continue
                expected=set()
                extra=0
                for k,a,b in marks:
                    token=source[a:b]
                    if selected.issuperset(token):
                        continue
                    case="outside" if selected.isdisjoint(token) else "partial"
                    expected.add((k,token,case))
                    checks[case]+=1
                    if (k,a,b) not in first:
                        extra+=1
                        checks["later_"+k]+=1
                present={(g["kind"],coordinates(g["ref"]),g["coverage"]) for g in actual}
                valid(len(actual)==len(expected) and present==expected,"wrong_coverage")
                valid(all(g["parent"]==mid and not any(g[k] for k in (
                    "speaker_verified","publication_eligible","retrieval_eligible")) for g in actual),"unsafe_gap")
                checks.update(uses=1,with_gap=int(bool(expected)),with_extra=int(bool(extra)),
                              only_extra=int(bool(extra) and len(expected)==extra))


def audit(check,store):
    import chapter_thread_desk as ui
    from catalog.models import Work
    from catalog.services.retrieval import ordered_compilation as oc
    from catalog.services.academic_reading import digest
    items,access,manifest,stages,preview,_,_,fresh=sources(check)
    groups=defaultdict(Counter)
    markers=[]
    expected={}
    checks=Counter()
    coverage=Counter()
    for item in items:
        ed=item["edition"]
        if ed not in stages[-1][2]["books"]:
            continue
        fresh()
        book=ui.authorized_volume(item,access,check)
        records,_=ui.ui.rebuild(book,manifest[ed],stages[-1],check)
        rows=ui.ui.review_sources(book,records,check)
        check_gaps(book,records,rows,coverage,check)
        wanted={}
        for mid,row in rows.items():
            uses=list(row["uses"].values())
            roles={role for u in uses for _,role in u["uses"]}
            legacy=(len(roles)>1 or any(u["revisit"] for u in uses) or
                    (row["label"] in ("限定","异议","自我修正") and roles=={"supports"}))
            gaps=[g for u in uses for g in u["gaps"]]
            if legacy or gaps:
                wanted[digest([ui.ui.ROLE_REVIEW,mid,row])]=gaps
                checks["previous"]+=int(legacy)
                checks["added"]+=int(not legacy)
        title=Work.objects.get(pk=item["work"]).title
        expected[ed]=[]
        for card in ui.ui.review_cards(book,title,records,check):
            expected[ed].append(key(card))
            valid(card["id"] in wanted,"wrong_card")
            gaps=wanted.pop(card["id"])
            printed={(p["page"],p["start"],p["end"]) for p in card["proofs"] if "提示 " in p["role"]}
            required={(s["page_number"],s["start"],s["end"]) for g in gaps for s in g["ref"]["segments"]}
            valid(printed==required and card["text"].count("所选分句外")==len(gaps),"missing_prompt")
            checks["hint_segments"]+=len(printed)
            if card["kind"].startswith("初读需留意"):
                checks["attention"]+=1
            valid("未明" in card["text"] or "发言者待核" in card["text"],"missing_notice")
            checks["cross_page"]+=int(len({p["page"] for p in card["proofs"] if p["role"].startswith("完整原句")})>1)
            for p in card["proofs"]:
                valid(p["edition"]==ed and book.pages[p["page"]-1].text[p["start"]:p["end"]]==p["exact"] and
                      p["url"]==ui.page_link(dict(asset=item["asset"],rev=item["rev"],
                         segments=[dict(page_number=p["page"])])),"text_drift")
                checks["locations"]+=1
        valid(not wanted,"missing_card")
        totals=counts(rows)
        valid(totals["drafts"]==sum(len(r["entries"]) for r in records),"not_all")
        groups[item["access"]].update(totals)
        markers.append(digest([book.snapshot,rows]))
    fresh()
    combined=sum(groups.values(),Counter())
    valid(combined["drafts"]==stages[-1][2]["counts"]["proposals"],"wrong_count")
    checks.update(desk_check(check,list(expected),expected,next(i["edition"] for i in items if i["edition"] not in expected)))
    fresh()
    import sequence_desk
    from catalog.services.retrieval import review_cues as cues
    files=[Path(__file__),Path(oc.__file__),Path(ui.ui.__file__),Path(sequence_desk.__file__),
           Path(cues.__file__),Path(cues.cues.__file__),Path(cues.argument_roles.__file__),
           Path(ui.__file__).parent/"Sources/ResearchDesk.swift"]
    report=dict(protocol=VERSION,shelf=SHA,preview=preview,counts=dict(combined),by_access=dict(groups),
        desk=dict(checks),coverage=dict(coverage),selection_protocol=cues.SELECTION_VERSION,
        samples=key(markers),code={p.name:sha(p) for p in files},
        expert_judgment=None)
    stamp=key(report)
    store.put(stamp,report)
    store.event(VERSION,stamp,"readonly",counts=dict(combined))
    print(stamp,dict(combined),flush=True)
    print("cards",dict(checks),flush=True)
    print("coverage",dict(coverage),flush=True)


if __name__=="__main__":
    safe(lambda:guarded(VERSION,audit))

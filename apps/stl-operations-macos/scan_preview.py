"""Display private, independently rechecked scan observations beside the existing, unchanged page cards."""
from collections import defaultdict
from catalog.services.academic_reading import digest,ensure
from catalog.services.research import scan_excerpts
from catalog.models import RevisionPage
import scan_page_desk as pages

STATUS="scan-preview.status.jsonl"
LABEL="补查暂存 · 尚未登记"
MANUAL="当前页面需另行核图"
REASONS={"unsupported_origin":"原件坐标","unsupported_frame":"页面或批注","unsupported_crop":"裁切坐标",
         "empty_recognition":"识别器没有返回文字"}


def inventory(work,entry,fetch):
    """Accept only the summary of a full no-inference replay, never a page batch."""
    stamp=digest(work)
    sync=fetch(entry["checkpoint"])
    report=fetch(sync["receipt"])
    plan=fetch(sync["inventory"])
    source=work["source"]
    ensure(sync["version"]=="scan-sync-1" and sync["base"]==sync["final"]==entry["worklist"]==
           plan["worklist"]==stamp and sync["source"]==source and not work.get("supplement")
           and sync["model_calls"]==sync["recognitions"]==0 and sync["counts"]==work["counts"]
           and report["plan"]==sync["inventory"] and plan["version"]=="remaining-scans-1"
           and report["batch"] is None and report["counts"].get("calls",0)==0
           and all(r["published"] is False and r["visual_review"] is r["academic_acceptance"] is None
                   for r in (work,sync,report)),"wrong_scan_replay")
    targets=plan["targets"]
    pending={r["page"]:r for r in work["pages"] if r["witness"] is None}
    ready=report["pointers"]
    manual={p for p,t in targets.items() if t["tag"] is None}
    count=len(targets)-len(manual)-len(ready)
    ensure(count>0 and pending.keys()==targets.keys() and ready.keys()<=pending.keys()-manual
           and all(targets[p]["reason"] in REASONS for p in manual)
           and all(tag==targets[p]["tag"] for p,(tag,_) in ready.items())
           and sync["action"]==dict(missing=count,available=len(ready),manual=len(manual),link=False)
           and report["counts"].get("available",0)==len(ready) and report["counts"]["needed"]==count,
           "wrong_scan_subset")
    return plan,ready,pending


def marks(row,plan,pair,snap,fetch):
    tag,stamp=pair
    data=fetch(tag,stamp)
    image=data["result"]
    states=image["states"]
    ensure(data["program"]==plan["program"] and image["visual_review"] is None
           and image["approved"] is False and image["snapshot"]==row["snapshot"]
           and image["content"]==row["checksum"]==snap.content_hash and image["page"]==row["page"]==str(snap.pk)
           and row["revision"]==str(snap.document_revision_id) and row["number"]==snap.page_number
           and image["layout"]==row["layout"]==digest([snap.blocks,snap.geometry])
           and plan["targets"][row["page"]]["tag"]==tag and row["witness"] is None
           and len(snap.blocks)==len(states) and {b["id"] for b in snap.blocks}==states.keys()
           and set(states.values())<=scan_excerpts.STATES and row["blocks"].keys()<=states.keys(),
           "stale_scan_observation")
    grouped=defaultdict(list)
    for n,block in enumerate(snap.blocks,1):
        bid=block["id"]
        if bid in row["blocks"]:
            cell=row["blocks"][bid]
            ensure(cell["observation"]=="unchecked","already_linked")
            grouped[states[bid],bool(cell["uses"])].append(str(n))
    lines=[LABEL+"。按下方块号核对原图，差异只作线索。"]
    for state in ("not_aligned","segmentation","different","spaces","same"):
        for used,label in ((True,"有引据"),(False,"仅作语境")):
            numbers=grouped.get((state,used))
            if numbers:
                lines.append(f"{pages.OBSERVATIONS[state]} · {label} · 第{'、'.join(numbers)}块")
    return "\n".join(lines)


def linked_exceptions(work,fetch):
    """Only explain pages that the final worklist itself still marks as lacking an observation."""
    report=fetch(work["supplement"])
    plan=fetch(report["plan"])
    original=fetch(plan["worklist"])
    targets=plan["targets"]
    pending={r["page"]:r for r in work["pages"] if r["witness"] is None}
    prior={r["page"]:r for r in original["pages"] if r["witness"] is None}
    ensure(report["batch"] is None and report["counts"].get("calls",0)==report["counts"].get("needed",0)==0
           and all(r["published"] is False and r["visual_review"] is r["academic_acceptance"] is None
                   for r in (original,work,report))
           and all(work[k]==original[k] for k in ("source","knowledge","layout","positions","checks","code"))
           and targets.keys()==prior.keys() and report["pointers"].keys()=={p for p,t in targets.items() if t["tag"]}
           and pending.keys()==targets.keys()-report["pointers"].keys()
           and all(r==prior[p] and targets[p]["tag"] is None and targets[p]["reason"] in REASONS
                   for p,r in pending.items()),"different_manual_list")
    return plan,{},pending


def open_pages(user,request,check,limit):
    """The worklist owns order, filters, cursors and links. Only decorate the current response."""
    def pointer():
        return pages.last(pages.BASE/STATUS)
    state=pages.heads()
    entry=pointer()
    result=pages.open_pages(user,request,check,limit)
    if not state[-1]:
        return result
    snapshot=pages.latest()
    branch,_=pages.compilation(snapshot)
    work=pages.current_worklist(branch,state)
    if not work:
        return result
    if work.get("supplement"):
        plan,ready,pending=linked_exceptions(work,pages.artifact)
    elif entry and entry["worklist"]==state[-1]["checkpoint"]:
        plan,ready,pending=inventory(work,entry,pages.artifact)
    else:
        return result
    manifest=pages.read("discourse-1/chapter-catalog.json",pages.MANIFEST)["editions"]
    selected=request["editions"]
    def authority():
        return pages.allowed(pages.current_operator(user),manifest,selected)
    allowed=authority()
    _,books=allowed
    by_revision=defaultdict(list)
    for row in pending.values():
        by_revision[row["revision"]].append(row)
    for item in result["shelf"]:
        rows=by_revision[books[item["id"]]["rev"]]
        saved=sum(r["page"] in ready for r in rows)
        manual=sum(plan["targets"][r["page"]]["tag"] is None for r in rows)
        if saved or manual:
            item["info"]+=(f" · 全版暂存 {saved} 页，另核 {manual} 页" if saved else f" · 另核 {manual} 页")
    for card in result["blocks"]:
        check()
        top=card["proofs"][0]
        ed=top["edition"]
        ensure(ed in selected and card["id"]==top["key"],"wrong_preview_scope")
        for row in by_revision[books[ed]["rev"]]:
            if row["number"]!=top["page"]:
                continue
            ensure(digest([pages.VERSION,row["snapshot"],row])==card["id"],"different_scan_card")
            pid=row["page"]
            target=plan["targets"][pid]
            if pid in ready:
                snap=RevisionPage.objects.get(pk=pid,document_revision_id=row["revision"])
                hint=marks(row,plan,ready[pid],snap,pages.artifact)
                card["kind"]+=" · 补查暂存"
            elif target["tag"] is None:
                hint=MANUAL+"（"+REASONS[target["reason"]]+"）。请先看原图与批注。"
                card["kind"]+=" · 单独核图"
            else:
                break
            card["text"]=hint+"\n\n当前登记记录\n"+card["text"]
            break
    check(True)
    ensure(entry==pointer() and state==pages.heads() and snapshot==pages.latest()
           and branch==pages.compilation(snapshot)[0] and allowed==authority(),"moved_preview")
    return result

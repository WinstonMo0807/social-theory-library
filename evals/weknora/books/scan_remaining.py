"""Inventory and incrementally cross-check only missing page witnesses. No live registration."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import platform
from unittest.mock import patch

from books import knowledge, physical_refresh as physical, scan_check as vision, scan_excerpts as excerpts
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from scholar import paired_trial
from scholar.edition_trial import BASE, StrictProbe, desk, key, session, sha, valid

VERSION = "remaining-scans-1"


def pending(work):
    seen, todo = set(), []
    for row in work["pages"]:
        valid(row["page"] not in seen and row["blocks"] and row["visual_review"] is None and
              row["academic_acceptance"] is None,"bad_worklist")
        seen.add(row["page"])
        if row["witness"] is None:
            valid(all(c["observation"]=="unchecked" for c in row["blocks"].values()),"partial_page")
            todo.append(row)
        else:
            valid(all(c["observation"]!="unchecked" for c in row["blocks"].values()),"partial_witness")
    return todo


def witness(row,snap,boxes,program,data):
    from catalog.services.research import image_crosscheck as proof, scan_excerpts as marks
    image = data["result"]
    valid(data["program"]==program and image["version"]==("subpixel-1" if boxes else proof.VERSION)
          and image.get("frame")== (key(boxes) if boxes else None)
          and image["page"]==row["page"] and image["snapshot"]==row["snapshot"]
          and image["content"]==row["checksum"] and image["layout"]==row["layout"]
          and image["states"].keys()=={b["id"] for b in snap.blocks}
          and image["states"].keys()>=row["blocks"].keys() and set(image["states"].values())<=marks.STATES
          and image["approved"] is False and image["visual_review"] is None,"unusable_image")
    return Counter(image["states"][bid] for bid,c in row["blocks"].items() if c["uses"])


def admitted(check):
    from books.argument_length import room_for_model
    from books.shelf_session import scheduled_pause
    from resource_cycle import host
    paired_trial.reserve(check,host.sample,scheduled_pause,room_for_model)


class EmptyPage(ValueError):
    """A successful native request returned no usable text. It cannot be a page witness."""


def empty_key(tag):
    return key(["empty-vision-page-1",tag])


def empty_reply(tag, fingerprint, number):
    return dict(tag=tag,reply=key(dict(pdfSha256=fingerprint,page=number,observations=[])),
                observations=0,reason="empty_recognition",approved=False,visual_review=None)


def check_empty(reply, fingerprint, number):
    # Never turn a protocol error, a different PDF, or a truncated or malformed reply into an exemption.
    if (type(reply) is dict and type(reply.get("page")) is int
            and reply==dict(pdfSha256=fingerprint,page=number,observations=[])):
        raise EmptyPage("empty_recognition")


def manual_target(store,tag,fingerprint,number,cited):
    uid = empty_key(tag)
    marker = store.get(uid)
    if marker is None:
        return None
    valid(key(marker)==key(empty_reply(tag,fingerprint,number)) and store.get(tag) is None,
          "conflicting_scan_receipt")
    return dict(tag=None,reason="empty_recognition",cited=cited,attempt=tag,receipt=key(marker))


def selected(order,plan,store,limit):
    """Choose only outstanding pages of a verified, immutable inventory. Never re-run a cached page."""
    valid(type(limit) is int and 1<=limit<=4,"batch_limit")
    rows = plan["targets"]
    valid(len(order)==len(set(order)) and rows.keys()==set(order),"different_queue")
    result = []
    for p in order:
        tag = rows[p]["tag"]
        if tag and store.get(tag) is None and store.get(empty_key(tag)) is None:
            result.append(p)
    return result[:limit]


def run(check,store,args):
    import fitz
    import scan_page_desk as ui
    from books import scan_frames, layout_impact
    from catalog.models import RevisionPage
    from catalog.services.research import book_review as review, scan_queue as queue, image_crosscheck as proof
    from catalog.services.research import revision_boxes

    watch,budget = limited(store,check)
    items,access,_,_,preview,edits,off,fresh = sources(watch)
    branch,receipt = ui.compilation(ui.latest())
    state = ui.heads()
    valid(state[-1]["checkpoint"]==args.checkpoint,"moved_worklist")
    work = ui.current_worklist(branch,state)
    visible = review.active(branch,state[0],ui.artifact(state[0]["checkpoint"]))
    valid(work and len(items)==58 and receipt["origin"]["preview"]==preview
          and receipt["origin"]["edits"]==key(edits)
          and ui.artifact(work["layout"])["code"]==layout_impact.programs(),"stale_inputs")
    loc = ui.artifact(work["positions"])
    valid(loc["source"]==work["source"] and loc["knowledge"]==work["knowledge"]
          and loc["layout"]==work["layout"] and not loc["unresolved"]
          and loc["protocol"]=="physical-refresh-2" and loc["published"] is False,"changed_positions")
    seed = ui.artifact(queue.VISION)
    program = seed["program"]
    folder = BASE/args.directory
    desk.verify_directory(folder)
    exe = folder/"recognize"
    valid(folder.name.startswith("scan-tool-") and folder.resolve().parent==BASE.resolve()
          and exe.is_file() and not exe.is_symlink() and sha(exe)==program["binary"]
          and program["native"]==vision.SOURCE==sha(Path("inference_service/native/recognize_review_pages.swift"))
          and program["binding"]==sha(Path(proof.__file__)) and program["cli"]==sha(Path(vision.__file__))
          and program["system"]==platform.mac_ver()[0], "changed_program")
    def code():
        return [sha(Path(p)) for p in (__file__,scan_frames.__file__,ui.__file__,physical.__file__,
                excerpts.__file__,revision_boxes.__file__,proof.__file__,vision.__file__,exe)]
    before = code()
    def current():
        watch()
        fresh()
        valid(ui.heads()==state and ui.compilation(ui.latest())[0]==branch,"moved_heads")

    todo = pending(work)
    order = [r["page"] for r in todo]
    valid(not set(order) & (off|set(seed["pages"])|set(ui.artifact(work["checks"])["pages"])),"changed_scope")
    envelope = dict(version=VERSION,worklist=args.checkpoint,program=program,code=before,fitz=fitz.VersionBind)
    plan = ui.artifact(args.plan) if args.plan else None
    if args.plan:
        valid(key(plan)==args.plan and all(plan[k]==v for k,v in envelope.items()),"stale_plan")
    chosen = set(selected(order,plan,store,args.batch)) if args.batch else set(order)
    groups = defaultdict(list)
    for row in todo:
        if row["page"] in chosen:
            groups[row["revision"]].append(row)
    targets,pointers,empty = {},{},{}
    stats,states = Counter(),Counter()
    current()
    for n,item in enumerate(items,1):
        watch()
        ed = item["edition"]
        if item["rev"] not in groups:
            continue
        current()
        part = ui.artifact(receipt["books"][ed])
        valid(part["ordinal"]==n and part["edition"]==ed,"changed_edition")
        book,records,_,_ = knowledge.reopen(item,access,part,watch)
        view = review.EditionReview(book,records,visible,watch)
        parents = {p["id"]:p for rec in records for p in rec["context"]}
        asset,parent,chain,depth = physical.lineage(item,off,watch)
        valid(loc["chains"][ed]==[chain,depth],"changed_lineage")
        files = [book.snapshot,str(asset.pk),str(parent.pk),asset.sha256,len(book.pages)]
        file,st = vision.verified(parent,book,watch)
        with fitz.open(str(file)) as pdf:
            valid(pdf.is_pdf and pdf.page_count==len(book.pages) and not pdf.needs_pass,"wrong_pdf")
            for row in groups[item["rev"]]:
                current()
                pid,number = row["page"],row["number"]
                valid(pid not in targets and file.stat()==st and pid not in off,"changed_page")
                snap = RevisionPage.objects.get(pk=pid,document_revision_id=item["rev"])
                ranges,_ = ui.page_blocks(book,row,snap,parents)
                bound = ui.bindings(view,row,snap,ranges)
                valid(not {k for u in bound for k in (u[0],u[2],u[3])} & off,"withdrawn_quote")
                page = pdf[number-1]
                parts = {(mid,j) for c in row["blocks"].values() for mid,j in c["parents"].items()}
                for mid,j in parts:
                    watch()
                    valid(mid not in off,"withdrawn_origin")
                    ref = parents[mid]
                    saved = excerpts.segment(book,ref,j,snap,[files,chain],loc,ui.artifact)
                    valid(physical.validate(book,ref,j,saved)=="scan"
                          and key(revision_boxes.locate(book,ref,j,snap,page))==key(saved),"moved_coordinates")
                cited = sum(bool(c["uses"]) for c in row["blocks"].values())
                stats.update(pages=1,blocks=len(ranges),cited=cited,context_pages=int(not cited),parts=len(parts))
                try:
                    boxes = scan_frames.frame(page,snap)
                except ValueError as exc:
                    if str(exc) not in {"unsupported_origin","unsupported_frame","unsupported_crop"}:
                        raise
                    valid(not args.batch,"changed_frame")
                    targets[pid] = dict(tag=None,reason=str(exc),cited=cited)
                    stats[str(exc)] += 1
                    stats["manual_cited"] += cited
                    continue
                rendered = vision.render(page,watch)
                tag = key([program,book.snapshot,pid,number,rendered,snap.blocks,snap.geometry])
                if boxes:
                    tag = key([tag,boxes,sha(Path(scan_frames.__file__))])
                manual = manual_target(store,tag,parent.sha256,number,cited)
                if manual:
                    valid(not args.batch,"stale_empty_page")
                    targets[pid] = manual
                    stats.update(empty_recognition=1,manual_cited=cited)
                    continue
                targets[pid] = dict(tag=tag,reason="subpixel" if boxes else "equal",cited=cited)
                stats[targets[pid]["reason"]] += 1
                if plan:
                    valid(targets[pid]==plan["targets"][pid],"changed_rendering")
                data = store.get(tag)
                if data is None and args.batch:
                    def observe():
                        admitted(watch)
                        current()
                        valid(file.stat()==st and code()==before,"changed_before_check")
                        reply,usage = vision.recognize(exe,program["binary"],file,parent.sha256,number,watch,current)
                        check_empty(reply,parent.sha256,number)
                        result = (scan_frames.compare(book,snap,page,reply,boxes) if boxes
                                  else proof.compare(book,snap,page,reply))
                        valid(file.stat()==st,"changed_file")
                        data = dict(program=program,result=result,usage=usage)
                        witness(row,snap,boxes,program,data)
                        return data
                    try:
                        data = store.step("scan-page",tag,observe,current)
                    except EmptyPage:
                        current()
                        valid(file.stat()==st and code()==before and store.get(tag) is None,"changed_file")
                        store.put(empty_key(tag),empty_reply(tag,parent.sha256,number))
                        empty[pid] = manual_target(store,tag,parent.sha256,number,cited)
                        valid(empty[pid] is not None,"missing_empty_receipt")
                        stats.update(empty_recognition=1,manual_cited=cited)
                        print("manual empty_recognition",n,number,cited,flush=True)
                    stats["calls"] += 1
                    budget.measure(stats["calls"],"supplement")
                    if pid in empty:
                        continue
                if data is None:
                    stats.update(needed=1,needed_cited=cited)
                else:
                    states.update(witness(row,snap,boxes,program,data))
                    pointers[pid] = [tag,key(data)]
                    stats.update(available=1,available_cited=cited)
            current()
            valid(file.stat()==st and physical.lineage(item,off,watch)[2:]==(chain,depth),"changed_after_check")
        print("checked",stats["pages"],"pages",flush=True)
        del book,records,view,parents
    current()
    valid(chosen==targets.keys() and code()==before and stats["calls"]<=(args.batch or 0)
          and stats["cited"]==stats["available_cited"]+stats["needed_cited"]+stats["manual_cited"]
          and sum(states.values())==stats["available_cited"],"incomplete")
    if not args.batch:
        inventory = dict(**envelope,targets=targets)
        if plan is not None:
            valid(inventory==plan,"changed_inventory")
        uid = key(inventory)
        store.put(uid,inventory)
        valid(ui.artifact(uid)==inventory,"missing_inventory")
    else:
        valid(chosen==pointers.keys() | empty.keys() and not pointers.keys() & empty.keys(),"not_completed")
        uid = args.plan
    status = dict(plan=uid,batch=args.batch,pointers=pointers,counts=dict(stats),cited=dict(states),
                  visual_review=None,academic_acceptance=None,published=False)
    current()
    if empty:
        status["manual"] = empty
    stamp = key(status)
    store.put(stamp,status)
    valid(ui.artifact(stamp)==status,"lost_receipt")
    print("inventory",uid,"receipt",stamp,dict(stats),dict(states),flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("checkpoint")
    cli.add_argument("directory")
    cli.add_argument("--plan")
    cli.add_argument("--batch",type=int,choices=range(1,5))
    args = cli.parse_args()
    if args.batch and not args.plan:
        cli.error("a verified page inventory is required")
    with patch.object(session,"Probe",paired_trial.ModelProbe if args.batch else StrictProbe):
        session.safe(lambda:session.protected("scan-remaining",bool(args.batch),
                     lambda check,store:run(check,store,args)))

"""Reopen only affected physical pages. Reuse prior Vision results, never grant approval."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
import platform

from books import knowledge, layout_impact, physical_refresh as physical, scan_check as vision
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited


def previous_pages(pointer, status, fetch, version, index):
    """Use only prior image observations. Rebuild selections and case decisions from current rows."""
    valid(status and status["state"]=="image_comparison" and status["checkpoint"]==pointer,
          "stale_image_head")
    previous = fetch(pointer)
    valid(previous["version"]==version and previous["index"]==index
          and previous["source"]==status["source"] and previous["approved"] is False
          and previous["published"] is False, "wrong_image_scope")
    return previous["pages"]


def segment(book,ref,j,snap,files,physicals,fetch):
    """Match a locator by content digest, edition, revision, page and geometry as in physical_refresh."""
    token = physical.identity(book,ref,j,snap,files,physicals["rule"])
    stamp = physicals["pointers"].get(token)
    valid(stamp, "missing_current_locator")
    memo = fetch(stamp)
    valid(memo["token"]==token and key(memo)==stamp,"wrong_current_locator")
    return memo["row"]


def cached_image(previous,pid,tag,fetch):
    binding = previous.get(pid)
    valid(binding and len(binding)==2 and binding[0]==tag, "needs_page_check")
    data = fetch(tag,binding[1])
    valid(key(data)==binding[1],"changed_image")
    return data


def run(check,store,args):
    import fitz
    import ordered_desk as ui
    from books import scan_frames
    from catalog.models import RevisionPage
    from catalog.services.research import book_review as review, scan_queue as queue, scan_dependencies
    from catalog.services.research import image_crosscheck as proof, revision_boxes, scan_excerpts as marks

    watch, budget = limited(store,check)
    items, access, _, _, preview, edits, off, fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/review.STATUS)
    visible = review.active(source, head, ui.artifact(head["checkpoint"]))
    status = desk.last(BASE/scan_dependencies.STATUS)
    layout = ui.artifact(status["checkpoint"])
    physicals = ui.artifact(args.positions)
    existing = desk.last(BASE/marks.STATUS)
    valid(len(items)==58 and layout["code"]==layout_impact.programs()
          and layout["source"]==physicals["source"]==source["checkpoint"]
          and layout["knowledge"]==physicals["knowledge"]==head["checkpoint"]
          and status["checkpoint"]==physicals["layout"] and not physicals["published"]
          and receipt["origin"]["preview"]==preview and receipt["origin"]["edits"]==key(edits),
          "changed_scope")
    folder = BASE/args.directory
    exe = folder/"recognize"
    desk.verify_directory(folder)
    seed = ui.artifact(queue.VISION)
    program = seed["program"]
    valid(folder.name.startswith("scan-tool-") and folder.resolve().parent == BASE.resolve()
          and exe.is_file() and not exe.is_symlink() and sha(exe)==program["binary"]
          and program["native"]==vision.SOURCE==sha(Path("inference_service/native/recognize_review_pages.swift"))
          and program["binding"]==sha(Path(proof.__file__)) and program["cli"]==sha(Path(vision.__file__))
          and program["system"]==platform.mac_ver()[0], "changed_program")

    def current():
        watch()
        fresh()
        valid(ui.compilation(ui.latest())[0]==source and desk.last(BASE/review.STATUS)==head
              and desk.last(BASE/scan_dependencies.STATUS)==status and desk.last(BASE/marks.STATUS)==existing,
              "changed_heads")

    located = {}
    previous = None
    if args.reuse:
        valid(not args.batch,"ambiguous_mode")
        previous = previous_pages(args.reuse,existing,ui.artifact,marks.VERSION,queue.INDEX)
    else:
        # Independent full walk remains the reference check for a sparse update.
        for token,stamp in physicals["pointers"].items():
            watch()
            memo = ui.artifact(stamp)
            row = memo["row"]
            if row["ref"] in layout["cases"]:
                valid(memo["token"]==token and (row["ref"],row["part"]) not in located, "duplicate")
                located[row["ref"],row["part"]] = row
    results, pointers, stats, cells, cited = {}, {}, Counter(), {}, {}
    calls = 0
    for n,item in enumerate(items,1):
        ed = item["edition"]
        wanted = layout["by_edition"].get(ed)
        if not wanted:
            continue
        current()
        part = ui.artifact(receipt["books"][ed])
        book, records, _, _ = knowledge.reopen(item,access,part,watch)
        view = review.EditionReview(book,records,visible,watch)
        cases, pages = queue.evidence(view, records, ui.artifact, watch)
        valid(sorted(cases)==wanted and all(key(c)==layout["cases"][mid] for mid,c in cases.items())
              and not (set(cases)|pages.keys()|view.entries.keys()) & off, "moved_line")
        asset, parent, chain, depth = physical.lineage(item,off,watch)
        files = [book.snapshot,str(asset.pk),str(parent.pk),asset.sha256,len(book.pages)]
        valid(physicals["protocol"]=="physical-refresh-2" and
              physicals["chains"][ed]==[chain,depth], "lineage_changed")
        file, st = vision.verified(parent, book, watch)
        pending = defaultdict(list)
        observed = {}
        for mid,case in cases.items():
            for j,seg in enumerate(case["ref"]["segments"]):
                pending[seg["page_number"]].append((mid,j))
        with fitz.open(str(file)) as pdf:
            valid(pdf.is_pdf and pdf.page_count==len(book.pages) and not pdf.needs_pass, "wrong_pdf")
            for number, keys in sorted(pending.items()):
                current()
                page = pdf[number-1]
                pid = book.pages[number-1].key
                snap = RevisionPage.objects.get(pk=pid, document_revision_id=item["rev"])
                rendered = vision.render(page, watch)
                for mid,j in keys:
                    if previous is not None:
                        watch()
                        valid((mid,j) not in located,"duplicate")
                        located[mid,j] = segment(book,cases[mid]["ref"],j,snap,[files,chain],physicals,ui.artifact)
                    ref, row = cases[mid]["ref"], located[mid,j]
                    state = physical.validate(book,ref,j,row)
                    if state=="scan":
                        found = revision_boxes.locate(book,ref,j,snap,page)
                        valid(key(found)==key(row), "shifted_blocks")
                    else:
                        from catalog.services.research.physical_quotation import Layer
                        fresh_row = physical.resolve(book,ref,j,snap,page,Layer.from_page(page))
                        valid(state=="layer" and key(fresh_row)==key(row), "shifted_layer")
                        stats["layer"] += 1
                if not any(located[k]["state"]=="block_hint" for k in keys):
                    continue
                valid(file.stat()==st, "moved_file")
                boxes = scan_frames.frame(page,snap)
                if boxes:
                    valid(pid not in seed["pages"], "shifted_frame")
                    stats["subpixel"] += 1
                if pid in seed["pages"]:
                    tag, stamp = seed["pages"][pid]
                    old = ui.artifact(vision.PHYSICAL)["pages"][pid]
                    valid(rendered==old["render"] and old["physical"]==number and old["source"]==ed
                          and tag==key([program,book.snapshot,pid,old,snap.blocks,snap.geometry]), "wrong_original")
                    data = ui.artifact(tag,stamp)
                    stats["prior"] += 1
                else:
                    tag = key([program,book.snapshot,pid,number,rendered,snap.blocks,snap.geometry])
                    if boxes:
                        tag = key([tag,boxes,sha(Path(scan_frames.__file__))])
                    data = (cached_image(previous,pid,tag,ui.artifact)
                            if previous is not None else store.get(tag))
                    if data is None:
                        if not args.batch:
                            raise ValueError("needs_page_check")
                        if calls >= 4:
                            current()
                            valid(file.stat()==st, "moved_file")
                            store.event("scan-excerpts",args.positions,"partial",calls=calls)
                            print("partial",calls,"next edition",n,"page",number,flush=True)
                            return

                        def observe():
                            reply, usage = vision.recognize(exe,program["binary"],file,parent.sha256,
                                                           number,watch,current)
                            result = (scan_frames.compare(book,snap,page,reply,boxes) if boxes
                                      else proof.compare(book,snap,page,reply))
                            valid(file.stat()==st, "file_changed")
                            return dict(program=program, result=result, usage=usage)
                        data = store.step("scan-page",tag,observe,current)
                        calls += 1
                        budget.measure(calls,"scan")
                        print("edition",n,"page",number,"usage",data["usage"],flush=True)
                image = data["result"]
                if previous is not None:
                    valid(previous.get(pid)==[tag,key(data)], "changed_image")
                if boxes:
                    valid(image["version"]=="subpixel-1" and image["frame"]==key(boxes), "changed_crop")
                valid(data["program"]==program and image["page"]==pid and image["snapshot"]==book.snapshot
                      and image["content"]==snap.content_hash and image["layout"]==pages[pid]["geometry"]
                      and image["states"].keys()=={b["id"] for b in snap.blocks}
                      and image["approved"] is False and image["visual_review"] is None, "wrong_image")
                observed[pid] = image
                pointers[pid] = [tag,key(data)]
        current()
        valid(file.stat()==st and physical.lineage(item,off,watch)[2:]==(chain,depth), "moved_file")
        for mid,case in cases.items():
            watch()
            ref = case["ref"]
            rows = [located[mid,j] for j in range(len(ref["segments"]))]
            used = {}
            for uid,role,rid,_ in case["uses"]:
                piece, = [p for p in view.entries[uid]["selected"] if p["ref"]["id"]==rid and p["role"]==role]
                valid(piece["parent"]==ref and rid not in off and [rid,role] in physicals["uses"][uid],
                      "wrong_citation")
                hints = {str(j):r for j,r in enumerate(rows)}
                used[rid] = [mid,physical.uses.trace(book,piece["ref"],ref,rows,hints,{})]
                valid(used[rid]==physicals["evidence"][rid], "changed_selection")
            result = marks.bind(book,case,rows,observed,used)
            marks.describe(result,book,case)
            for r in rows:
                for block in r.get("blocks",[]):
                    pair = r["page_id"],block["id"]
                    cells[pair] = observed[pair[0]]["states"][pair[1]]
            for _, selections in used.values():
                for j,kind,ids in selections:
                    if kind=="scan":
                        for bid in ids:
                            pair = rows[j]["page_id"],bid
                            cited[pair] = cells[pair]
            results[mid] = result
            stats.update(sentences=1, citations=len(case["uses"]), cross_page=int(len(rows)>1))
            print(n,[r["page"] for r in rows],result["counts"],result["selected"],flush=True)
        del book, records, view
    current()
    valid(results.keys()==layout["cases"].keys(), "incomplete")
    stats.update(pages=len(pointers),blocks=len(cells),selected=len(cited))
    obj = dict(version=marks.VERSION,source=source["checkpoint"],knowledge=head["checkpoint"],
               positions=args.positions,layout=status["checkpoint"], index=queue.INDEX,
               program=[sha(Path(m)) for m in (__file__,marks.__file__,physical.__file__,scan_frames.__file__)],
               counts=dict(stats), all_states=dict(Counter(cells.values())), selected_states=dict(Counter(cited.values())),
               cases=results, pages=pointers, approved=False, published=False)
    uid = key(obj)
    if previous is not None:
        valid(calls==0 and previous==pointers, "changed_image_set")
        print("reused pages",len(pointers),"locators",len(located),"of",len(physicals["pointers"]),flush=True)
    elif not args.batch:
        valid(existing.get("checkpoint")==uid, "verification_mismatch")
    store.put(uid,obj)
    valid(ui.artifact(uid)==obj, "lost_receipt")
    current()
    if existing.get("checkpoint")!=uid:
        desk.append(BASE,marks.STATUS,dict(checkpoint=uid,source=source["checkpoint"],state="image_comparison"))
    print(uid,dict(stats),obj["all_states"],obj["selected_states"],"calls",calls,flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--positions",required=True)
    cli.add_argument("--directory",required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--batch",action="store_true")
    mode.add_argument("--reuse",metavar="IMAGE_CHECKPOINT",
                      help="Rebind only the same stored images to fresh quotation locators, without OCR.")
    args = cli.parse_args()
    safe(lambda:protected("scan-excerpts",args.batch,lambda check,store:run(check,store,args)))

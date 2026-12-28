"""Reconcile all current scan citations with the narrow layout queue. No OCR, inference or approval."""
from argparse import ArgumentParser
from pathlib import Path
from unittest.mock import patch

from books import knowledge, layout_impact, physical_refresh as physical, scan_excerpts as excerpts
from d2_ordered_wiki import sources
from d2_scholar_trial import limited
from scholar.edition_trial import BASE, StrictProbe, desk, key, session, sha, valid


def subset(current, prior):
    valid(prior["protocol"]==current["protocol"]=="physical-refresh-2"
          and prior["rule"]==current["rule"] and prior["chains"]==current["chains"]
          and prior["published"] is False and prior["academic_acceptance"] is None
          and all(prior[field].items()<=current[field].items() for field in
                  ("pointers","sentences","uses","evidence")), "not_incremental")
    return current["sentences"].keys()-prior["sentences"].keys()


def supplemental(original,plan,summary,prior,program,signature):
    """Extend an existing review only from the full post-batch replay, never a partial invocation."""
    valid(plan["worklist"]==key(original) and summary["plan"]==key(plan)
          and plan["program"]==program and plan["code"]==signature
          and original["published"] is summary["published"] is False
          and original["visual_review"] is original["academic_acceptance"] is None
          and summary["visual_review"] is summary["academic_acceptance"] is None,"stale_supplement")
    targets = plan["targets"]
    rows = {r["page"]:r for r in original["pages"]}
    observed = {p for p,row in rows.items() if row["witness"] is not None}
    valid(len(rows)==len(original["pages"]) and prior.keys()==observed and
          targets.keys()==rows.keys()-observed and all(
          r["cited"]==sum(bool(c["uses"]) for c in rows[p]["blocks"].values())
          for p,r in targets.items()),"mixed_sources")
    eligible = {p for p,row in targets.items() if row["tag"]}
    added = summary["pointers"]
    valid(summary["batch"] is None and summary["counts"].get("calls",0)==0
          and summary["counts"].get("needed",0)==0 and eligible and eligible==added.keys()
          and all(len(pair)==2 and targets[p]["tag"]==pair[0] for p,pair in added.items()),
          "incomplete_supplement")
    return {**prior,**added}


def extra_images(stamp,existing,fetch,prior,program,inputs):
    from books import scan_frames, scan_remaining as scans, scan_check as vision
    from catalog.services.research import revision_boxes, image_crosscheck as proof
    import scan_page_desk as ui
    import fitz
    summary = fetch(stamp)
    plan = fetch(summary["plan"])
    original = fetch(plan["worklist"])
    valid(plan["version"]==scans.VERSION and plan["fitz"]==fitz.VersionBind
          and original["version"]==existing["version"] and key(summary)==stamp
          and all(original[k]==existing[k]==v for k,v in inputs.items())
          and (key(existing)==key(original) or existing.get("supplement")==stamp),"wrong_worklist")
    signature = [sha(Path(p)) for p in (scans.__file__,scan_frames.__file__,ui.__file__,
                 physical.__file__,excerpts.__file__,revision_boxes.__file__,proof.__file__,vision.__file__)]
    return supplemental(original,plan,summary,prior,program,[*signature,program["binary"]])


def run(check,store,args):
    import ordered_desk as ui
    from catalog.models import RevisionPage
    from catalog.services.research import (book_review as review, scan_queue as queue, scan_worklist,
        scan_excerpts as marks, scan_dependencies as policy)
    watch,budget = limited(store,check)
    items,access,_,_,preview,edits,off,fresh = sources(watch)
    branch,receipt = ui.compilation(ui.latest())
    status = desk.last(BASE/review.STATUS)
    visible = review.active(branch,status,ui.artifact(status["checkpoint"]))
    layout = desk.last(BASE/policy.STATUS)
    images = desk.last(BASE/marks.STATUS)
    loc = ui.artifact(args.positions)
    checks = ui.artifact(args.checks)
    pointers = excerpts.previous_pages(args.checks,images,ui.artifact,marks.VERSION,queue.INDEX)
    newer = subset(loc,ui.artifact(args.previous))
    head = desk.last(BASE/scan_worklist.STATUS)
    current_work = ui.artifact(head["checkpoint"]) if head else None
    inputs = dict(positions=args.positions,checks=args.checks,previous=args.previous,source=loc["source"],
                  knowledge=loc["knowledge"],layout=loc["layout"])
    linked = args.supplement
    if current_work and all(current_work[k]==v for k,v in inputs.items()):
        linked = linked or current_work.get("supplement")
    program = ui.artifact(queue.VISION)["program"]
    if linked:
        valid(current_work is not None,"missing_worklist")
        pointers = extra_images(linked,current_work,ui.artifact,pointers,program,inputs)
    valid(len(items)==58 and receipt["origin"]["preview"]==preview and key(edits)==receipt["origin"]["edits"]
          and loc["published"] is False and loc["academic_acceptance"] is None and not loc["unresolved"]
          and loc["source"]==checks["source"]==branch["checkpoint"]
          and loc["knowledge"]==checks["knowledge"]==status["checkpoint"]
          and loc["layout"]==checks["layout"]==layout["checkpoint"]
          and ui.artifact(layout["checkpoint"])["code"]==layout_impact.programs()
          and checks["positions"]==args.positions and visible==loc["uses"].keys(), "stale_receipts")
    def code():
        return [sha(Path(module)) for module in (__file__,scan_worklist.__file__,excerpts.__file__,
                physical.__file__,physical.uses.__file__,marks.__file__)]
    before = code()
    def current():
        watch()
        fresh()
        valid(ui.compilation(ui.latest())[0]==branch and desk.last(BASE/review.STATUS)==status
              and desk.last(BASE/policy.STATUS)==layout and desk.last(BASE/marks.STATUS)==images
              and desk.last(BASE/scan_worklist.STATUS)==head,"moved")
    work,delta = scan_worklist.ScanWorklist(),scan_worklist.ScanWorklist()
    seen,bindings,selected,verified = set(),{},set(),set()
    for n,item in enumerate(items,1):
        watch()
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        asset,parent,chain,depth = physical.lineage(item,off,watch)
        valid(loc["chains"][ed]==[chain,depth] and part["edition"]==ed and part["ordinal"]==n,"changed_book")
        if not part["entry"]["bindings"]:
            valid(not part["summary"]["counts"]["second"],"missing_readings")
            continue
        current()
        book,records,_,_ = knowledge.reopen(item,access,part,watch)
        view = review.EditionReview(book,records,visible,watch)
        files = [book.snapshot,str(asset.pk),str(parent.pk),asset.sha256,len(book.pages)]
        rows,pages,refs = {},{},{}
        for record in records:
            watch()
            context = {ref["id"]:ref for ref in record["context"]}
            valid(record["id"] not in off,"withdrawn")
            for line in record["coverage"]:
                mid = line["id"]
                valid(mid not in seen and mid not in off,"withdrawn_or_duplicate")
                seen.add(mid)
                ref = refs[mid] = context[mid]
                if loc["sentences"][mid]=="layer":
                    continue
                valid(loc["sentences"][mid]=="scan","unresolved")
                book.verify(ref)
                pieces = rows[mid] = []
                for j,s in enumerate(ref["segments"]):
                    watch()
                    pid = s["page_id"]
                    valid(pid not in off,"withdrawn_page")
                    if pid not in pages:
                        snap = RevisionPage.objects.get(pk=pid,document_revision_id=item["rev"])
                        witness = None
                        if pid in pointers:
                            tag,digest = pointers[pid]
                            data = excerpts.cached_image(pointers,pid,tag,ui.artifact)
                            valid(data["program"]==program and key(data)==digest,"different_program")
                            witness = data["result"]
                            verified.add(pid)
                        pages[pid] = snap,witness
                    snap,image = pages[pid]
                    row = excerpts.segment(book,ref,j,snap,[files,chain],loc,ui.artifact)
                    pieces.append(row)
                    kind = physical.validate(book,ref,j,row)
                    valid(kind in {"scan","layer"},"incomplete")
                    if kind=="scan":
                        work.add(row,snap,image)
                        if mid in newer:
                            delta.add(row,snap,image)
        for uid,entry in view.entries.items():
            watch()
            valid(uid not in off and uid not in bindings,"changed_draft")
            bindings[uid] = []
            for part in entry["selected"]:
                ref,parent,role = part["ref"],part["parent"],part["role"]
                mid,rid = parent["id"],ref["id"]
                valid(rid not in off and parent==refs[mid] and loc["evidence"][rid][0]==mid,"moved_quote")
                bindings[uid].append([rid,role])
                selected.add(rid)
                if mid in rows:
                    pieces = rows[mid]
                    uses = physical.uses.trace(book,ref,parent,pieces,{str(j):p for j,p in enumerate(pieces)},{})
                    valid([mid,uses]==loc["evidence"][rid],"wrong_selection")
                    work.cite(uid,role,rid,mid,uses)
                    if mid in newer:
                        delta.cite(uid,role,rid,mid,uses)
        del book,records,view,rows,pages,refs
        if n%4==0:
            budget.measure(n,"scan-worklist")
            print("edition",n,flush=True)
    current()
    stats = work.counts()
    priority = work.verify_priority(checks)
    valid(verified==pointers.keys() and seen==loc["sentences"].keys() and selected==loc["evidence"].keys()
          and loc["uses"]==bindings and stats["sentences"]==loc["counts"]["sentences_scan"]
          and stats["uses"]==loc["counts"]["citations_scan"] and before==code(),"incomplete_worklist")
    for item in items:
        valid(list(physical.lineage(item,off,watch)[2:])==loc["chains"][item["edition"]],"changed_lineage")
    result = dict(version=scan_worklist.VERSION,code=before,positions=args.positions,checks=args.checks,
                  previous=args.previous,
                  source=loc["source"],knowledge=loc["knowledge"],layout=loc["layout"],
                  pages=work.export(),counts=stats,priority=priority,new_sentences=len(newer),increment=delta.counts(),
                  visual_review=None,academic_acceptance=None,published=False,model_calls=0)
    if linked:
        result["supplement"] = linked
    stamp = key(result)
    current()
    store.put(stamp,result)
    valid(ui.artifact(stamp)==result,"lost_receipt")
    current()
    if desk.last(BASE/scan_worklist.STATUS).get("checkpoint")!=stamp:
        desk.append(BASE,scan_worklist.STATUS,dict(checkpoint=stamp,source=loc["source"],
                    state="private_page_review",version=scan_worklist.VERSION))
    valid(desk.last(BASE/scan_worklist.STATUS)["checkpoint"]==stamp,"different_worklist")
    print("worklist",stamp,stats,"priority",priority,"increment",len(newer),result["increment"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("positions")
    cli.add_argument("checks")
    cli.add_argument("previous")
    cli.add_argument("--supplement")
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("scan-worklist",False,lambda check,store:run(check,store,args)))

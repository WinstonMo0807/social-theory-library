"""Refresh private scan review after reading. Only existing witnesses, never OCR or approval."""
from argparse import ArgumentParser, Namespace
from collections import Counter
import gc
from pathlib import Path
from unittest.mock import patch

from books import physical_refresh, reading_loop, scan_excerpts, scan_remaining, scan_worklist
from scholar.edition_trial import BASE, StrictProbe, desk, key, session, sha, valid


def private(work):
    valid(work["published"] is False and work["visual_review"] is None
          and work["academic_acceptance"] is None and work["model_calls"]==0,"not_private")


def decide(work, report, plan):
    """Only an independently recomputed, complete, unbatched inventory can be linked."""
    private(work)
    pages = {r["page"] for r in scan_remaining.pending(work)}
    targets = plan["targets"]
    valid(report["plan"]==key(plan) and plan["worklist"]==key(work)
          and report["batch"] is None and report["published"] is False
          and report["visual_review"] is report["academic_acceptance"] is None
          and report["counts"].get("calls",0)==0 and pages==targets.keys(),
          "different_inventory")
    saved = report["pointers"]
    eligible = {p for p,t in targets.items() if t["tag"]}
    manual = pages-eligible
    empty = {p for p in manual if targets[p]["reason"]=="empty_recognition"}
    valid(report["counts"].get("empty_recognition",0)==len(empty) and all(
          all(isinstance(t,str) and len(t)==64 and all(c in "0123456789abcdef" for c in t)
              for t in (targets[p].get("attempt"),targets[p].get("receipt"))) for p in empty),
          "missing_empty_attempt")
    valid(all((p in empty or targets[p]["reason"] in {"unsupported_origin","unsupported_frame","unsupported_crop"})
              and targets[p]["tag"] is None for p in manual)
          and saved.keys()<=eligible and all(len(pair)==2 and pair[0]==targets[p]["tag"]
                                            for p,pair in saved.items())
          and report["counts"].get("pages",0)==len(pages)
          and report["counts"].get("available",0)==len(saved)
          and report["counts"].get("needed",0)==len(eligible)-len(saved),
          "inconsistent_counts")
    missing = len(eligible)-len(saved)
    valid(not work.get("supplement") or not eligible,"partial_link")
    return dict(missing=missing,manual=len(manual),available=len(saved),
                link=bool(eligible and not missing))


def verify_update(work, updated, report):
    """Every citation, role, previous observation and manual exception must survive linking."""
    private(updated)
    saved = report["pointers"]
    valid(updated.get("supplement")==key(report) and
          all(work[k]==updated[k] for k in ("source","knowledge","layout","positions","previous",
              "checks","version","code","new_sentences","priority")),"moved_during_link")
    cited = Counter()
    after = {r["page"]:r for r in updated["pages"]}
    valid(len(work["pages"])==len(after)==len(updated["pages"]),"lost_page")
    for r in work["pages"]:
        new = after.pop(r["page"])
        if r["page"] not in saved:
            valid(new==r,"changed_untouched_page")
            continue
        valid(new["witness"] is not None and r["witness"] is None and
              {k:v for k,v in new.items() if k not in ("blocks","witness")}==
              {k:v for k,v in r.items() if k not in ("blocks","witness")} and
              new["blocks"].keys()==r["blocks"].keys() and
              all(dict(c,observation="unchecked")==r["blocks"][bid]
                  for bid,c in new["blocks"].items()),"moved_evidence")
        cited.update(c["observation"] for c in new["blocks"].values() if c["uses"])
    valid(dict(cited)==report["cited"],"changed_observations")
    valid(len(scan_remaining.pending(updated))==len(scan_remaining.pending(work))-len(saved),
          "incomplete_link")


def run(check,store,args):
    import scan_page_desk as ui, scan_preview
    from catalog.services.research import scan_excerpts as marks, scan_worklist as queue

    def current(module):
        return desk.last(BASE/module.STATUS)["checkpoint"]

    def fingerprint():
        return [sha(Path(m.__file__)) for m in (physical_refresh,scan_excerpts,scan_worklist,
                scan_remaining,reading_loop,ui,marks,queue,scan_preview)]+[sha(Path(__file__))]

    heads = reading_loop.current_heads()
    code = fingerprint()
    def guard():
        check()
        valid(reading_loop.current_heads()==heads and fingerprint()==code,"different_inputs")

    def stage(module,**options):
        guard()
        uid = reading_loop.invoke(check,store,module.run,Namespace(**options))
        guard()
        gc.collect()
        return uid

    old_id = current(queue)
    old = ui.artifact(old_id)
    private(old)
    valid(heads[0]==args.source and key(old)==old_id,"wrong_source")
    valid(old["code"]==[sha(Path(m.__file__)) for m in (scan_worklist,queue,scan_excerpts,
          physical_refresh,physical_refresh.uses,marks)],"changed_worklist_program")
    images = current(marks)
    if reading_loop.heads(old)==heads:
        valid(old["checks"]==images,"different_image_head")
        previous,positions = old["previous"],old["positions"]
    else:
        previous = old["positions"]
        positions = stage(physical_refresh,previous=previous)
        loc = ui.artifact(positions)
        valid(not loc["unresolved"] and reading_loop.heads(loc)==heads,"unresolved_positions")
        scan_worklist.subset(loc,ui.artifact(previous))
        # An interruption may have left the image status ahead of the worklist.
        before,active = ui.artifact(old["checks"]),ui.artifact(images)
        valid(images==old["checks"] or (active["pages"]==before["pages"]
              and active["positions"]==positions and reading_loop.heads(active)==heads),
              "unrelated_image_head")
        images = stage(scan_excerpts,positions=positions,directory=args.directory,
                       reuse=images,batch=False)
    valid(current(marks)==images and current(queue)==old_id,"moved_before_listing")
    options = dict(positions=positions,previous=previous,checks=images)
    base = stage(scan_worklist,**options,supplement=None)
    valid(current(queue)==base and (reading_loop.heads(old)!=heads or base==old_id),
          "different_replay")
    work = ui.artifact(base)
    report_id = stage(scan_remaining,checkpoint=base,directory=args.directory,plan=None,batch=None)
    report = ui.artifact(report_id)
    plan = ui.artifact(report["plan"])
    action = decide(work,report,plan)
    final = base
    if action["link"]:
        final = stage(scan_worklist,**options,supplement=report_id)
        verify_update(work,ui.artifact(final),report)
    branch,_ = ui.compilation(ui.latest())
    head = ui.heads()
    result = ui.current_worklist(branch,head)
    guard()
    valid(result and current(queue)==final==key(result) and current(marks)==images
          and reading_loop.heads(result)==heads,"stale_worklist")
    counts = result["counts"]
    outstanding = len(scan_remaining.pending(result))
    valid(outstanding==action["manual"]+action["missing"]+
          (action["available"] if action["missing"] else 0),"unaccounted_pages")
    data = dict(version="scan-sync-1",source=args.source,code=code,base=base,final=final,
                inventory=report["plan"],receipt=report_id,action=action,counts=counts,
                model_calls=0,recognitions=0,academic_acceptance=None,visual_review=None,published=False)
    stamp = key(data)
    store.put(stamp,data)
    guard()
    valid(ui.artifact(stamp)==data and head==ui.heads(),"changed_after_sync")
    if action["missing"] and action["available"]:
        # A pointer to the no-OCR replay for private display, never an amendment to the worklist.
        entry = dict(worklist=base,checkpoint=stamp)
        scan_preview.inventory(work,entry,ui.artifact)
        guard()
        valid(ui.heads()==head,"moved_before_preview")
        if desk.last(BASE/scan_preview.STATUS).get("checkpoint")!=stamp:
            desk.append(BASE,scan_preview.STATUS,entry)
        valid(desk.last(BASE/scan_preview.STATUS)["checkpoint"]==stamp,"missing_preview")
    print("synced",stamp,"work",final,"inventory",report["plan"],action,
          "observed",counts["prior_pages"],"of",counts["pages"],flush=True)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--source",required=True)
    cli.add_argument("--directory",required=True)
    args = cli.parse_args()
    with patch.object(session,"Probe",StrictProbe):
        session.safe(lambda:session.protected("sync-scan-review",False,lambda c,s:run(c,s,args)))

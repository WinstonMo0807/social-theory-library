"""Preflight or deliver two real, sequential public-source previews to one private draft.

Nothing here launches a model, shares a KB, publishes an article or alters the catalogue.
"""
from argparse import ArgumentParser
from pathlib import Path
import re

import d2_ordered_wiki as pilot
import d2_adopted_draft as adopted
from d2_bound_service import BASE, ROOT, check, read, log, run, safe, freeze, sha, desk
from d2_console import WIKI_BUILD, WIKI_SHA
from d2_discourse_plan import guarded, key
from d2_voice_cycle import resident


ROOT_DIR = BASE/"ordered-native-1"


class Journal(adopted.Journal):
    def __init__(self, home):
        self.home = home

    def path(self, number, kind):
        desk.verify_directory(self.home)
        check(1 <= number <= 3 and kind in ("intent", "verified"), "unsupported_state")
        path = self.home/f"v{number}-{kind}.json"
        check(not path.is_symlink(), "linked_file")
        return path


def verify_code(report):
    from catalog.services.retrieval import ordered_wiki, wiki_updates, wiki_delivery, correction_history
    from catalog.services import academic_notebook, academic_links
    import d2_ordered_delivery
    modules = (ordered_wiki, ordered_wiki.oc, wiki_updates, wiki_delivery, correction_history,
               academic_notebook, academic_links, pilot, d2_ordered_delivery)
    check({Path(m.__file__).name:sha(Path(m.__file__)) for m in modules}==report["code"],"code_changed")


def current(guard,report):
    from catalog.services.academic_reading import digest
    verify_code(report)
    items,access,manifest,stages,preview,events,withdrawn,fresh = pilot.sources(guard)
    check(report["preview"]==preview and events==report["events"] and report["shelf"]==pilot.SHA
          and report["protocol"]==pilot.VERSION and report["mode"]=="offline_replay","changed_preview")
    selected,=report["series"]
    item = items[selected["index"]-1]
    check(item["access"]=="public","not_public")
    _,series=pilot.reopen(item,access,manifest,stages,guard)
    pages=[]
    for group in series:
        for page in group:
            if page.spec["page_metadata"]["projection"]!=selected["projection"]:
                continue
            check(not page.graph.affected(withdrawn),"stale_sources")
            d=page.render()
            if not pages or d!=pages[-1]:
                pages.append(d)
    check(len(pages)==2 and [digest(p) for p in pages]==[v["stamp"] for v in selected["stages"]]
          and pages[0]["spec"]==pages[1]["spec"],"wrong_versions")
    previous, next_draft = [p["draft"] for p in pages]
    check(set(map(tuple,previous["dependencies"])) < set(map(tuple,next_draft["dependencies"]))
          and next_draft["content"].startswith(previous["content"]+"\n\n"), "not_append_only")
    fresh()
    return pages,fresh


def selection(report):
    return dict(audit=key(report), target=key(adopted.target()), build=WIKI_SHA,
                code=sha(Path(__file__)), adapter=sha(Path(adopted.__file__)))


def folder(report):
    ROOT_DIR.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(ROOT_DIR)
    # A page always uses the same local journal, even on a new preflight.
    identity=report["series"][0]["projection"]
    check(re.fullmatch("[a-f0-9]{64}",identity),"bad_projection")
    home=ROOT_DIR/identity
    home.mkdir(mode=0o700,exist_ok=True)
    desk.verify_directory(home)
    return home


def trial(guard,store,stamp,deliver):
    from resource_cycle import inactive
    check(re.fullmatch("[a-f0-9]{64}",stamp) and inactive() and sha(WIKI_BUILD)==WIKI_SHA
          and not resident(guard),"preflight")
    report=store.get(stamp)
    check(report and key(report)==stamp,"wrong_audit")
    pages,fresh=current(guard,report)
    home=folder(report)
    if not deliver:
        recovery_probe(home,pages,fresh)
    gate=selection(report)
    seal=freeze(home/("selection-"+key(gate)+".json"),gate)
    fresh()
    print("verified",seal,[len(p["draft"]["dependencies"]) for p in pages],
          [len(p["draft"]["content"].encode()) for p in pages],flush=True)
    if deliver:
        check(deliver==seal,"not_selected")
    return report,home,gate


def write_series(pages,journal,native,recheck):
    from catalog.services.retrieval.wiki_updates import synchronize
    from catalog.services.academic_reading import digest
    states=[]
    recheck()
    row=native.read()
    n=row["version"] if row is not None else 0
    check(type(n) is int and 0<=n<=len(pages),"unexpected_version")
    if row is not None:
        check(n and row["content"]==pages[n-1]["draft"]["content"],"foreign_page")
    # A retry after a second write never sends the first version again.
    for d in pages[n:]:
        def fresh():
            recheck()
            return digest([native.kb,d])
        for _ in range(3):
            result=synchronize(d,journal,native,fresh)
            states.append(result)
            if result=="complete":
                break
        check(result=="complete","write_incomplete")
    current_page=pages[-1]
    def latest():
        recheck()
        return digest([native.kb,current_page])
    for _ in range(2):
        result=synchronize(current_page,journal,native,latest)
        states.append(result)
        check(result in ("complete","recovered"),"unexpected_write")
    check(result=="complete" and native.read()["version"]==len(pages), "not_current")
    return states


def recovery_probe(home,pages,fresh):
    """Exercise the actual disk journal and sender on a simulated lost second reply."""
    from tempfile import mkdtemp
    from tests.test_citation_changes import Native
    class LostSecond(Native):
        def apply(self,spec,content,n):
            self.interrupt=n==1
            return super().apply(spec,content,n)
    out=Path(mkdtemp(dir=home,prefix="offline-"))
    native=LostSecond()
    try:
        write_series(pages,Journal(out),native,fresh)
    except TimeoutError:
        check(len(native.rows)==2 and not Journal(out).read(2,"verified"),"wrong_timeout")
    else:
        raise RuntimeError("missing_timeout")
    recovered=write_series(pages,Journal(out),native,fresh)
    again=write_series(pages,Journal(out),native,fresh)
    check(recovered==["recovered","complete"] and again==["complete","complete"]
          and len(native.rows)==2,"recovery_failed")
    receipt=dict(offline=True,states=recovered,repeat=again,writes=len(native.rows),
                 files={p.name:sha(p) for p in out.glob("v*.json")})
    check(len(receipt["files"])==4,"missing_journal")
    print("recovery",out.name,freeze(out/"check.json",receipt),flush=True)


def deliver(c,config,output,sample,report,home,gate):
    from d2_model_probe import usage
    from edition_audit import expected_documents, inventory
    offset=(ROOT/"usage.jsonl").stat().st_size
    before=adopted.meter(c)
    old=expected_documents(c,read(ROOT/"manifest.json"),read(ROOT/"phase3-20261224/receipt.json"))
    original=inventory(c,old,config["embedding"],c.guard)
    pages,fresh=current(c.guard,report)
    native=adopted.Native(c,pages[0]["spec"]["slug"])
    journal=Journal(home)
    def recheck():
        c.guard()
        check(sample("check") and selection(report)==gate and native.kb==adopted.target(),"wrong_target")
        fresh()
        native.private()
    states=write_series(pages,journal,native,recheck)
    calls=native.calls
    again=write_series(pages,journal,native,recheck)
    check(calls==native.calls and calls<=2 and again==["complete","complete"],"repeated_change")
    check(before==adopted.meter(c) and not usage(ROOT/"usage.jsonl",offset)
          and inventory(c,old,config["embedding"],c.guard)==original and sample("final"),"changed_inventory")
    receipt=dict(audit=gate["audit"],states=states,writes=calls,versions=2,repeat_writes=0,
                 models=0,status="draft",published=False,production=False)
    log(output,"result",receipt=freeze(output/"report.json",receipt),**receipt)


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--audit",required=True)
    parser.add_argument("--deliver",metavar="SEAL")
    args=parser.parse_args()
    def main():
        prepared=[]
        def prepare(check,store):
            prepared.extend(trial(check,store,args.audit,args.deliver))
        guarded("ordered-native-preflight",prepare)
        if args.deliver:
            run("ordered-native",lambda *a: deliver(*a,*prepared),program=WIKI_BUILD,pin=WIKI_SHA)
    safe(main)

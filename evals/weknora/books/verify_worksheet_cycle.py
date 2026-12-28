"""Check the paired isolation receipts offline, without logging in or advancing the shelf."""
from argparse import ArgumentParser
import json
from statistics import median

from books import worksheet_cycle as cycle
from contexts.session import safe, protected
from d2_bound_service import FOLDER, LIVE, check, desk, sha
from d2_discourse_plan import key


def evidence(folder,seal,mode,*,sources=False,overlap=False,annotation=False,increment=False,links=127):
    check(sum([sources,overlap,annotation,increment])<=1,"ambiguous_history")
    prefix, versions = (("increment-",6) if increment else ("annotation-",11) if annotation else ("overlap-",10) if overlap else
                        ("source-",6) if sources else ("voice-",4))
    check(folder.parent==FOLDER and folder.name.startswith(prefix+mode+"-"),"wrong_folder")
    desk.verify_directory(folder)
    def rows(name):
        f = folder/name
        check(f.is_file() and not f.is_symlink(),"invalid_log")
        return [json.loads(line) for line in f.read_text().splitlines()]
    events = rows("steps.jsonl")
    steps = {event["stage"]:event for event in events}
    wanted = ["login"] if mode=="delivery" else ["start","login","wikiDraft","state"]
    check(len(events)==len(steps) and list(steps)==["selected","headroom",*wanted,"verified","shutdown","complete"]
          and steps["selected"]["directory"]==folder.name and steps["headroom"]["samples"]==[1]*5
          and steps["selected"]["seal"]==steps["complete"]["seal"]==seal and steps["shutdown"]["inactive"]
          and steps["complete"]["production"] is False and steps["complete"]["models"]==0
          and steps["verified"]["versions"]==steps["complete"]["versions"]==versions,"incomplete")
    saved = steps["verified"]
    if mode=="delivery" and increment:
        first=saved["first"]
        check(type(first) is int and 0<=first<=versions and saved["confirmed"]==versions
              and saved["interrupted"] is (first<4) and saved["recovered"] in ((1,) if first<4 else (0,1))
              and steps["login"]["normal"] and saved["writes"]==versions-first
              and saved["repeat_writes"]==0 and saved["publication"] is False
              and sha(folder/"WeKnora.before")==steps["shutdown"]["restored"],"invalid_increment")
    elif mode=="delivery":
        writes = 1 if annotation else 4 if overlap else 2
        check((not sources or saved["first"]==4) and (not overlap or saved["first"]==6)
              and (not annotation or saved["first"]==10)
              and steps["login"]["normal"] and saved["writes"]==writes and saved["repeat_writes"]==0
              and saved["states"].count("written")==writes and saved["publication"] is False
              and sha(folder/"WeKnora.before")==steps["shutdown"]["restored"],"not_first_cycle")
    else:
        check(all(steps[k]["response"]["ok"] for k in wanted),"browser")
        state = steps["state"]["response"]["value"]
        page = steps["wikiDraft"]["response"]["value"]
        check(state["login"]==1 and state["authStatus"]==200 and not any(
              state[k] for k in ("refresh","blocked","external","errors","uiErrors"))
              and page["readerMatch"] and page["links"]==saved["urls"]==links
              and page["draft"] and page["notice"] and page["rows"]==page["automatic"]==versions
              and page["manual"]==0 and page["active"]==1 and page["checks"]==[True]*(versions-1), "wrong_history")
    data = rows("resource.jsonl")
    def rss(row,service=None):
        return sum(s["rss"] or 0 for s in row["services"] if service is None or s["name"]==service)
    phases = {}
    for phase in ("A_before","B","A_after"):
        group = [p for p in data if p["phase"]==phase]
        expected = "ready" if phase=="B" else "stopped"
        check(len(group)==6 and all(len({s["name"] for s in p["services"]})==7 and
              all(s["state"]==expected for s in p["services"]) for p in group),"partial_interval")
        phases[phase] = [median(values) for values in (
            [rss(p) for p in group],[rss(p,"vector") for p in group],
            [p["metrics"]["memory"] for p in group],[p["metrics"]["swap"] for p in group])]
    return dict(folder=folder.name,steps=sha(folder/"steps.jsonl"),samples=sha(folder/"resource.jsonl"),
                program=steps["shutdown"]["restored"],start=events[0]["at"],end=events[-1]["at"],
                observations=len(data),phases=phases,peak=max(map(rss,data)),
                swap_change=data[-1]["metrics"]["swap"]-data[0]["metrics"]["swap"])


def unchanged_projection(previous,current):
    """Allow only the three shelf pointers to move, never content, recipients or dependencies."""
    pointers = {"source","knowledge","layout"}
    check(set(previous)==set(current)==pointers|{"selection","baseline","stages","sizes","publication","code"}
          and all(previous[k]==current[k] for k in previous.keys()-pointers)
          and previous["publication"] is False and current["publication"] is False,
          "changed_projection")
    return any(previous[k]!=current[k] for k in pointers)


def same_exercise(previous,current,fetch):
    """A later shelf may recheck the very same private projection, never create a new online result."""
    fields = {"parent","source","code","exercise","publication","target","baseline","stages","impact"}
    check(set(previous) == set(current) == fields
          and all(previous[k] == current[k] for k in fields - {"source","parent","impact"})
          and current["exercise"] is True and current["publication"] is False,
          "different_exercise")
    old, new = fetch(previous["parent"]), fetch(current["parent"])
    changed = unchanged_projection(old,new)
    check(previous["source"] == old["source"] and current["source"] == new["source"]
          and previous["impact"]["sentence"] == current["impact"]["sentence"]
          and all(previous["impact"]["counts"][name] == current["impact"]["counts"][name]
                  for name in ("direct","context"))
          and (previous == current or changed and previous["source"] != current["source"]),
          "different_trigger")
    return changed


def verify(checkpoint,store,args):
    from resource_cycle import inactive
    import sys
    sys.path.insert(0,str(LIVE))
    from deploy import old,backup,new,server
    check(inactive(),"not_stopped")
    overlap = getattr(args,"overlap",False)
    annotation = getattr(args,"annotation",False)
    increment = getattr(args,"increment",False)
    if increment:
        from books import worksheet_increment as exercise
        live,pages,journal,kb,fresh = exercise.assemble(checkpoint,store,args)
    elif annotation:
        from books import worksheet_annotation as exercise
        live,pages,journal,kb,fresh = exercise.assemble(checkpoint,store,args)
    elif overlap:
        from books import worksheet_overlap as exercise
        live,pages,journal,kb,fresh = exercise.assemble(checkpoint,store,args)
    elif args.sources:
        from books import worksheet_sources as exercise
        live,pages,journal,kb,fresh = exercise.assemble(checkpoint,store,args)
    else:
        live,pages,journal,kb,fresh = cycle.assemble(checkpoint,store,args)
    seal = args.seal
    fetch = cycle.compile_book.fetcher(store)
    previous,current = fetch(seal),fetch(live)
    if increment:
        from d2_bound_service import read
        bound=journal.home/"increment-selection.json"
        amount=current["results"]["stages"][-1]["links"]
        check(live==seal and current==previous and not bound.is_symlink() and read(bound)==dict(seal=seal)
              and exercise.history(kb,pages,journal)==len(pages)==6
              and len(exercise.browser_job(pages)["links"])==amount
              and current["stages"][1]==current["stages"][-1] and current["results"]["shared_added"]>0,
              "wrong_increment")
        changed=False
    elif annotation:
        check(exercise.verified(kb,pages,journal)==11 and live==seal and current==previous
              and len(exercise.browser_job(pages)["links"])==current["counts"]["links"]>127,
              "different_annotation")
        changed = False
    elif overlap:
        check(exercise.prefix(kb,pages,journal)==10 and live==seal and current==previous, "different_overlap")
        changed = False
    elif args.sources:
        check(exercise.prefix(kb,pages,journal)==6, "different_exercise")
        changed = same_exercise(previous,current,fetch)
    else:
        changed = unchanged_projection(previous,current)
        check(cycle.reconcile(kb,pages,journal)==4,"unconfirmed")
    mode=dict(sources=args.sources,overlap=overlap,annotation=annotation,increment=increment,
              links=amount if increment else current["counts"]["links"] if annotation else 127)
    a = evidence(FOLDER/args.delivery,seal,"delivery",**mode)
    b = evidence(FOLDER/args.vue,seal,"vue",**mode)
    check(a["end"]<b["start"] and a["program"]==b["program"]==new==sha(server) and sha(backup)==old,
          "not_restored")
    def receipt_path(i,k):
        if annotation:
            if i==11:
                return journal.following.path(i,k)
            previous=journal.prior
            return (previous.previous if i<=6 else previous.following).path(i,k)
        log = (journal.previous if i<=6 else journal.following) if overlap else journal
        return log.path(i,k)
    proof = dict(seal=seal,delivery=a,vue=b,journal={p.name:sha(p) for i in range(1,len(pages)+1)
                 for k in ("intent","verified") for p in [receipt_path(i,k)]})
    check(len(proof["journal"])==2*len(pages),"incomplete_journal")
    fresh()
    stamp = key(proof)
    if not changed:
        store.put(stamp,proof)
    check(store.get(stamp)==proof and inactive(),"missing_proof")
    if increment:
        from wiki_increment_desk import STATUS
        prior=desk.last(cycle.BASE/STATUS)
        if prior.get("checkpoint")!=stamp:
            fresh()
            check(inactive() and desk.last(cycle.BASE/STATUS)==prior,"moved_pointer")
            desk.append(cycle.BASE,STATUS,dict(checkpoint=stamp))
        check(desk.last(cycle.BASE/STATUS)["checkpoint"]==stamp,"lost_increment")
    for run in (a,b):
        mib = 1048576
        prior,ready,after = [run["phases"][p] for p in ("A_before","B","A_after")]
        print(run["folder"],"MiB (rss, vector, peak, host difference, swap change)",
              [round(v/mib,2) for v in (ready[0],ready[1],run["peak"],
               ready[2]-(prior[2]+after[2])/2,run["swap_change"])])
    if changed:
        # A read-only compatibility receipt. Never mint a new online result for later editions.
        receipt = dict(prior=stamp,current=live,stored=seal,online=False,writes=0)
        store.put(key(receipt),receipt)
        check(fetch(key(receipt))==receipt,"lost_reconciliation")
        print("unchanged",key(receipt))
    print("verified",stamp)


if __name__=="__main__":
    cli = ArgumentParser()
    for field in ("after","seal","delivery","vue"):
        cli.add_argument("--"+field,required=True)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--sources",action="store_true")
    mode.add_argument("--overlap",action="store_true")
    mode.add_argument("--annotation",action="store_true")
    mode.add_argument("--increment",action="store_true")
    cli.add_argument("--baseline")
    cli.add_argument("--inventory")
    cli.add_argument("--book",type=int)
    cli.set_defaults(resume=None)
    args = cli.parse_args()
    fields=(args.baseline,args.inventory,args.book)
    if not (all(fields) if args.increment else all(x is None for x in fields)):
        cli.error("Only --increment requires --baseline, --inventory and --book.")
    from scholar.edition_trial import StrictProbe, session
    from unittest.mock import patch
    with patch.object(session,"Probe",StrictProbe):
        safe(lambda:protected("verify-voice-sheet",False,lambda check,store:verify(check,store,args)))

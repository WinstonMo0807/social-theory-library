"""Exercise the Mac operator's two read-only paths without opening or grading any prompt here."""
from collections import Counter
import os
import sys
from pathlib import Path
from time import monotonic, sleep

from d2_discourse_plan import key, safe, sha, valid
from d2_chapter_budget import ChapterBudget


def verify(check, store, study="scholar"):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from unittest.mock import patch
    bundle = os.environ.get("QUALIFIER_PACKAGE")
    if bundle:
        sys.path.insert(0, bundle)
    else:
        app = Path(__file__).resolve().parents[3]/"apps/stl-operations-macos"
        sys.path[:0] = [str(app/"api/catalog/services"),str(app)]
    import operations_host as host
    import blind_review as blind
    from catalog.services import academic_reading as reading
    import context_desk
    import research_desk as ui

    if bundle:
        folder = Path(bundle).resolve()
        valid(folder.name == "Resources" and folder.parent.parent.suffix == ".app" and
              all(Path(m.__file__).resolve().is_relative_to(folder) for m in
                  (blind, context_desk, ui, reading)), "outside_package")
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0] == "on", "not_readonly")
    # Keep the offline checker independent from online import and deployment modules.
    budget = ChapterBudget(store,host.sample)
    def watch():
        check()
        if monotonic()>=budget.next_sample:
            budget.measure(0,"scholar")
    watch()
    admin, reader = (get_user_model().objects.get(username="stl-test-"+kind, is_active=True)
                     for kind in ("admin","reader"))
    def access():
        return blind.access_for(blind.citation_reader(admin))
    complement = study=="scholar_complement"
    paired = study.startswith("scholar_paired")
    fourth = study.startswith("scholar_theory")
    reading_panel = study in ("scholar_reading","scholar_paired_reading","scholar_theory_reading")
    by_page = complement or reading_panel
    outside = study.endswith("_outside")
    name = "scholar_paired" if paired else "scholar_current" if by_page else study.removesuffix("_outside")
    if fourth:
        name = "scholar_theory"
    valid(name in ("scholar","scholar_current","scholar_paired","scholar_theory"),"wrong_study")
    current = name=="scholar_current"
    expected = (blind.SCHOLAR_CURRENT, blind.SCHOLAR_CURRENT_OUTSIDE) if current else (
        blind.SCHOLAR, blind.SCHOLAR_OUTSIDE)
    total = 2117 if current else 2074
    if paired:
        expected = (blind.SCHOLAR_PAIRED,blind.SCHOLAR_PAIRED_OUTSIDE)
        total = 2204
    if fourth:
        expected = (blind.SCHOLAR_THEORY, blind.SCHOLAR_THEORY_OUTSIDE)
        total = 2111
    stamp, queue, scope = blind.select_queue(study,access())
    if by_page:
        signature, size = (blind.SCHOLAR_READING,296) if reading_panel else (blind.SCHOLAR_COMPLEMENT,192)
        if paired:
            signature, size = blind.SCHOLAR_PAIRED_READING,226
        if fourth:
            signature, size = blind.SCHOLAR_THEORY_READING,189
        valid(stamp==signature and len(scope)==58 and len(queue)==size
              and all(c["adjudicated"] is False and c["role"] is None and
                      set(c)=={"id","edition","revision","asset","segments","page_source",
                               "source_revision","role","source","adjudicated"} for _,c in queue),
              "bad_complement")
    else:
        valid(stamp==expected[int(outside)] and len(scope)==58 and len(queue)==(192 if outside else total),
              "wrong_study")
    if outside:
        # Recheck the disjointness by actual position, not just the differently salted candidate IDs.
        _,prior,old_scope = blind.select_queue(name,access())
        def address(pair):
            q,c = pair
            return (q,c["edition"],c["asset"],c["revision"],tuple(map(tuple,c["segments"])))
        valid(old_scope==scope and {q for q,_ in queue}=={q for q,_ in prior} and len(prior)==total
              and len(queue)==len(set(map(address,queue)))==192
              and set(map(address,queue)).isdisjoint(map(address,prior))
              and {c["id"] for _,c in queue}.isdisjoint(c["id"] for _,c in prior)
              and all(c["adjudicated"] is False and c["role"] is None and
                      set(c).isdisjoint({"paths","stratum","rank","score","arm"}) for _,c in queue),
              "not_independent")
    # One entry per question. Prefer an interval spanning pages, never select by answer or rank.
    samples = {}
    for index,(question,candidate) in enumerate(queue):
        across = len({s[0] for s in candidate["segments"]})>1
        if question not in samples or (across and not samples[question][1]):
            samples[question] = (index,across)
    expected_questions = (26 if fourth else 28 if paired else 31) if reading_panel else 48
    valid(len(samples)==expected_questions,"missing_questions")
    targets = ([(i,len({s[0] for s in c["segments"]})>1) for i,(_,c) in enumerate(queue)]
               if outside or complement else list(samples.values()))
    if reading_panel:
        # One per nonempty prompt plus every crossing. All page proofs are checked at panel assembly.
        selected = {i for i,_ in targets}
        targets.extend((i,True) for i,(_,c) in enumerate(queue)
                       if i not in selected and len({s[0] for s in c["segments"]})>1)
    stats = Counter()
    for n,(index,across) in enumerate(targets,1):
        watch()
        q,c = queue[index]
        loc = blind.rebound(c,access())
        request = dict(op="researchDesk",study=study,index=index,blind=True)
        response = ui.serve(admin,request)
        pages = list(dict.fromkeys(t[0] for t in c["segments"]))
        valid(response.keys()=={"id","question","title","exact","url","pages","total","index","saved",
                                "completed","previouslyRead"} and response["title"] and
              response["id"]==c["id"] and response["question"]==q and response["total"]==len(queue)
              and response["pages"]==pages and response["index"]==index and not response["saved"] and
              response["exact"]==loc["exact"] and response["url"]==(loc.get("page_url") or blind.citation(loc)),
              "wrong_item")
        watch()
        around = dict(op="researchDesk",supplement=dict(study=study,index=index,id=c["id"]),
                      word="",cue="any")
        if by_page:
            with patch.object(reading,"authorized_volume",wraps=reading.authorized_volume) as opened:
                packet = ui.serve(admin,around)
                valid(opened.call_count==1 and response["exact"]=="\n".join(
                      part["exact"] for part in loc["segments"]), "duplicate_load_or_changed_text")
                stats["context_opens"]+=opened.call_count
        else:
            packet = ui.serve(admin,around)
        valid(packet["masked"] and not any(packet[k] for k in
              ("words","sections","related","total","offset")) and packet["local"],"not_masked")
        focus = [p for p in packet["local"] if p["kind"]=="focus"]
        valid([[p["target"]["page"],p["start"],p["end"]] for p in focus]==c["segments"] and
              all(p["target"]["revision"]==c["revision"] and p["target"]["asset"]==c["asset"]
                  for p in packet["local"]) and
              [p["text"] for p in focus]==[p["exact"] for p in loc["segments"]], "wrong_context")
        stats.update(items=1,cross_page=int(across),segments=len(focus),
                     context_pieces=len(packet["local"])-len(focus))
        if n==1:
            if by_page:
                import copy
                changed = copy.deepcopy(c)
                changed["page_source"]["segments"][-1]["content_hash"]="0"*64
                try:
                    blind.rebound(changed,access())
                except ValueError as exc:
                    valid(str(exc)=="evidence_changed","unexpected_guard")
                    stats["stale_quote_denied"]+=1
                else:
                    raise ValueError("accepted_stale_quote")
            resume = dict(op="researchDesk",study=study,blind=True)
            opened = ui.serve(admin,resume)
            valid(opened==ui.serve(admin,resume) and not opened["saved"] and
                  (opened["completed"]==len(queue) or not opened["previouslyRead"]) and
                  opened["id"]==queue[opened["index"]][1]["id"],"bad_resume")
            stats["resume"]+=1
            other = (name if outside or by_page else name+"_outside")
            try:
                ui.serve(admin,dict(around,supplement=dict(around["supplement"],study=other)))
            except ValueError as exc:
                valid(str(exc)=="changed_review_item","wrong_guard")
                stats["cross_study_denied"]+=1
            else:
                raise ValueError("mixed_study")
            for req in (request,around):
                try:
                    ui.serve(reader,req)
                except PermissionError:
                    stats["access_denied"]+=1
                else:
                    raise ValueError("access")
            for req in (dict(request,index=len(queue)),dict(request,index=False)):
                try:
                    ui.serve(admin,req)
                except ValueError:
                    stats["invalid_index_denied"]+=1
                else:
                    raise ValueError("index")
        if n%4==0:
            budget.measure(n,"read")
            print("checked",n,flush=True)
            sleep(.5)
    watch()
    blind.current_scope(scope,access())
    stats["questions"] = len(samples)
    valid(stats["questions"]==expected_questions and stats["items"]==len(targets) and
          stats["resume"]==stats["cross_study_denied"]==1 and
          stats["access_denied"]==stats["invalid_index_denied"]==2,
          "incomplete_checks")
    receipt = dict(counts=dict(stats),desk=stamp,candidates=len(queue),human_decisions=None,
                   code={Path(m).name:sha(Path(m)) for m in
                         (__file__,blind.__file__,context_desk.__file__,ui.__file__)})
    if bundle:
        receipt.update(binary=sha(folder.parent/"MacOS/STLOperations"),installed=False)
        return receipt
    proof = key(receipt)
    store.put(proof,receipt)
    valid(store.get(proof)==receipt,"receipt")
    print("verified",proof,dict(stats),flush=True)


def packaged(study, exercise=None):
    """A self-contained app has no theory compiler. Store only local check metrics here."""
    import json
    import tempfile
    from contexts.session import BASE, Probe, TrialGuard, desk

    os.umask(0o077)
    desk.verify_directory(BASE)
    directory = Path(tempfile.mkdtemp(prefix="scholar-desk-",dir=BASE))
    print("package check",directory.name,flush=True)
    desk.verify_directory(directory)
    class Samples:
        def event(self,job,handle,status,**data):
            desk.append(directory,"samples.jsonl",dict(job=job,key=handle,status=status,**data))
    # Use the same live baseline as the active session, including foreground swap-out limits.
    probe = Probe()
    try:
        with TrialGuard(directory,study,read=probe.read) as guard:
            guard.check()
            from readonly import g
            valid(g is not None,"no_generation")
            report = (verify(guard.check,Samples(),study) if exercise is None else
                      exercise(guard.check,Samples(),study,directory))
            guard.check()
            path = directory/"metrics.json"
            with path.open("x") as out:
                json.dump(report,out,sort_keys=True)
            valid(json.loads(path.read_bytes())==report,"receipt")
            guard.check()
            print("verified",key(report),report["counts"],flush=True)
    except InterruptedError as exc:
        desk.append(directory,"samples.jsonl",dict(status="paused",**probe.pause_fields(exc)))
        raise


if __name__=="__main__":
    from argparse import ArgumentParser
    from contexts.session import protected
    parser = ArgumentParser()
    paths = parser.add_mutually_exclusive_group()
    paths.add_argument("--outside",action="store_true")
    paths.add_argument("--complement",action="store_true")
    paths.add_argument("--reading",action="store_true")
    edition = parser.add_mutually_exclusive_group()
    edition.add_argument("--current",action="store_true")
    edition.add_argument("--paired",action="store_true")
    edition.add_argument("--fourth",action="store_true")
    args = parser.parse_args()
    if (args.complement and not args.current) or (args.reading and not (args.current or args.paired or args.fourth)):
        parser.error("Select a trial with a matching review panel.")
    study = ("scholar_current" if args.current else "scholar")+("_outside" if args.outside else "")
    if args.complement:
        study = "scholar_complement"
    if args.reading:
        study = "scholar_reading"
    if args.paired or args.fourth:
        name = "scholar_theory" if args.fourth else "scholar_paired"
        study = name+("_reading" if args.reading else "_outside" if args.outside else "")
    if os.environ.get("QUALIFIER_PACKAGE"):
        safe(lambda:packaged(study))
    else:
        from unittest.mock import patch
        from scholar.edition_trial import StrictProbe
        with patch("contexts.session.Probe",StrictProbe):
            safe(lambda:protected(study+"-desk",False,lambda check,store:verify(check,store,study)))

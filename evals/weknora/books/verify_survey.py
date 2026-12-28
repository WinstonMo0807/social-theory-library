"""Isolated literal coverage control. Signed candidate by default, separate source diagnostic."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
from time import monotonic
from unittest.mock import patch


def make_decoder(folder, check):
    """Exercise the production Swift DTO and destination validation. No response body on disk."""
    src = Path(__file__).resolve().parents[3]/"apps/stl-operations-macos/Sources"
    model,sep,_ = (src/"WordSurvey.swift").read_text().partition("private struct SurveyChoice:")
    if not sep:
        raise ValueError("missing_model")
    swift = folder/"main.swift"
    swift.write_text(model + r"""
struct Input: Decodable {
  let result: SurveyPage
  let editions: [String]
  let forms, cursor: Int
  let edition: String
}
let bytes = FileHandle.standardInput.readDataToEndOfFile()
guard let packet = try? JSONDecoder().decode(Input.self,from:bytes),
      packet.result.valid(books:Set(packet.editions), forms:packet.forms,
                          edition:packet.edition, offset:packet.cursor),
      !packet.result.valid(books:[], forms:packet.forms, edition:packet.edition, offset:packet.cursor),
      !packet.result.valid(books:Set(packet.editions), forms:0, edition:packet.edition, offset:packet.cursor)
else { exit(2) }
""")
    exe = folder/"decode"
    proc = subprocess.Popen(["xcrun","swiftc","-j","1",str(src/"ContextPage.swift"),str(swift),"-o",str(exe)])
    try:
        while proc.poll() is None:
            check()
            try:
                proc.wait(timeout=.35)
            except subprocess.TimeoutExpired:
                pass
        if proc.returncode:
            raise ValueError("swift_build")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=8)
    def decode(result, data, edition="", cursor=0):
        check()
        packet = dict(result=result,editions=data["editions"],forms=len(data["terms"]),edition=edition,cursor=cursor)
        subprocess.run([str(exe)],input=json.dumps(packet,ensure_ascii=False).encode(),
                       check=True,timeout=5,stderr=subprocess.DEVNULL)
        check()
    return decode


def run():
    """Only a signed isolated app may produce a survey-package result."""
    root = Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
    if (root.parts[-3:] != ("STL-Review.app","Contents","Resources")
            or not root.is_relative_to(Path(os.environ["DEST"]).resolve())):
        raise ValueError("isolated_candidate_only")
    subprocess.run(["codesign","--verify","--strict",str(root.parent.parent)],check=True)
    exercise_scope(root,True)


def source_check():
    """Pre-build diagnostic against current sources. Never accept an app path here."""
    repo=Path(__file__).resolve().parents[3]
    if os.environ.get("QUALIFIER_PACKAGE") or Path(os.environ["ST"]).resolve()!=repo:
        raise ValueError("isolated_source_only")
    exercise_scope(repo/"apps/stl-operations-macos",False)


def exercise_scope(root,signed):
    if not signed:
        sys.path.insert(0,str(root/"api/catalog/services"))
    sys.path.insert(0,str(root))
    # Bind the Mac overlay before the shared preflight imports its own resource collector.
    import compilation_status, operations_host
    import reading_conditions
    from contexts import preflight
    if Path(reading_conditions.__file__).resolve()!=root/"reading_conditions.py":
        raise ValueError("different_scheduler")
    def scheduled_pause():
        return None if reading_conditions.broker(waiting=True)=="idle" else "scheduler_paused"
    from scholar.verify_desk import packaged, safe, valid, sha

    def exercise(guard, store, study, directory):
        next_check = 0
        def check():
            nonlocal next_check
            guard()
            if monotonic()>=next_check:
                if scheduled_pause() or not preflight.continuity():
                    raise InterruptedError("foreground")
                next_check=monotonic()+1
        check()
        sys.path.insert(0,str(root))
        from django.contrib.auth import get_user_model
        from django.db import connection
        from readonly import g
        from d2_inventory import SHA, SHELF, read_locked
        from catalog.services import academic_reading
        from catalog.services.retrieval import word_survey, academic_exact
        import survey_desk as app, research_desk as ui
        modules = (app,ui,word_survey,academic_exact,academic_reading,operations_host,compilation_status,reading_conditions)
        if signed:
            valid(all(Path(m.__file__).resolve().is_relative_to(root) for m in modules),"mixed_runtime")
        else:
            core=root.parents[1]/"api/catalog/services"
            valid(all(Path(m.__file__).resolve().parent==root for m in (app,ui,compilation_status,reading_conditions))
                  and all(Path(m.__file__).resolve().is_relative_to(core) for m in
                          (word_survey,academic_exact,academic_reading))
                  and Path(operations_host.__file__).resolve()==root/"api/catalog/services/operations_host.py",
                  "mixed_sources")
        code=[sha(Path(m.__file__)) for m in modules]
        with connection.cursor() as cur:
            cur.execute("show transaction_read_only")
            valid(cur.fetchone()[0]=="on","requires_readonly")
        admin,reader = [get_user_model().objects.get(username="stl-test-"+v,is_active=True)
                        for v in ("admin","reader")]
        original = read_locked(SHELF,SHA)
        ids = [v["edition"] for v in original["items"]]
        valid(len(ids)==58 and original["generation"]==str(g.pk),"wrong_shelf")
        frozen = app.live_scope(admin,ids)
        actor,statuses,items = frozen
        by_id = {v["edition"]:v for v in items}
        valid(all(by_id[v["edition"]].items() <= v.items() for v in original["items"]),"wrong_source")
        # Pre-declared control: no question from the ranked retrieval trials.
        decode = make_decoder(directory,check)
        words = ["社会行动","社會行動","社会行为","有意义的行动","social action",
                 "理想类型","理想型","官僚制","官僚制度","bureaucracy","未见词形对照QX927435"]
        data = dict(editions=ids,terms=words,spacing="exact",question="查验不同词形的原文分布")
        details,elapsed = Counter(),[]
        counts = [0]*len(words)
        def call(mode, user=admin, **extra):
            check()
            reply = ui.serve(user,dict(op="researchDesk",survey=dict(data,mode=mode,**extra)))
            check()
            return reply

        with patch.object(app,"ROOT",directory/"survey"):
            try:
                call("status",user=reader)
                raise AssertionError("reader_access")
            except PermissionError:
                details["reader_denied"] += 1
            page = call("status")
            valid(page["total"]==58 and not page["done"],"not_new")
            seal = page["seal"]
            boundary = None
            for n,item in enumerate(items,1):
                ed = item["edition"]
                started = monotonic()
                page = call("step",seal=seal)
                elapsed.append(round(1000*(monotonic()-started)))
                valid(len(page["done"])==n and page["done"][-1]["id"]==ed,"progress")
                row = page["done"][-1]
                book = app.authorized_volume(item,statuses,check,raw_only=True)
                if boundary is None:
                    for p,q in zip(book.pages,book.pages[1:]):
                        x,y = "".join(p.text.split()),"".join(q.text.split())
                        if min(len(x),len(y))>=15 and len(set(x[-12:]+y[:12]))>=12:
                            boundary = ed,p.number,x[-12:]+y[:12]
                            break
                # Original one-term reader independently builds and verifies the coordinate references.
                expected = []
                for i,word in enumerate(words):
                    for ref in book.literal(word,check):
                        s = ref["segments"]
                        expected.append((i,s[0]["page_number"],s[0]["start"],s[-1]["page_number"],
                                         s[-1]["end"],ref["id"]))
                        counts[i] += 1
                expected.sort(key=lambda p:(p[3],p[4],p[1],p[2],p[0]))
                with closing(app.open_cache(seal)) as db:
                    actual = db.execute("""SELECT form,p,a,q,b FROM matches
                                           WHERE ed=? ORDER BY num""",(ed,)).fetchall()
                valid([v[:5] for v in expected]==actual,"lost_or_extra_position")
                valid(row["total"]==len(expected) and not row["reviewed"]
                      and row["pages"]==len(book.pages) and row["blank"]==sum(not p.text.strip() for p in book.pages)
                      and row["crossing"]==sum(v[1]!=v[3] for v in expected)
                      and row["variants"]==[sum(v[0]==i for v in expected) for i in range(len(words))],
                      "incorrect_counts")
                details.update(editions=1,pages=len(book.pages),blank=row["blank"],hits=row["total"],
                               crossing=row["crossing"],positive=int(bool(expected)))
                if expected:
                    last = ((len(expected)-1)//app.LIMIT)*app.LIMIT
                    for cursor in sorted({0,last}):
                        view = call("read",seal=seal,edition=ed,cursor=cursor)
                        valid([v["proof"] for v in view["hits"]]==
                              [r[-1] for r in expected[cursor:cursor+app.LIMIT]],"wrong_proofs")
                        for hit in view["hits"]:
                            for part in hit["parts"]:
                                target = part["target"]
                                p = book.pages[target["page"]-1]
                                valid(target["revision"]==item["rev"] and target["asset"]==item["asset"]
                                      and part["id"]==p.key and p.text[part["start"]:part["end"]]==part["exact"],
                                      "wrong_reader_page")
                            details["reopened"] += 1
                del book
                if n%8==0 or n==58:
                    valid(call("status",editions=ids[::-1])==page,"lost_checkpoint")
                    decode(page,data)
                    details["resumes"] += 1
                    print("checked",n,details["hits"],flush=True)
            valid(counts[-1]==0 and boundary and counts[0]>0 and sum(counts)>0,"bad_control")
            # A separate, one-edition interpolation control. Never persist the passage as a search term.
            ed,n,word = boundary
            data.update(terms=[word,words[-1]],editions=[ed],spacing="ignore_space")
            sub = call("status")
            valid(sub["total"]==1 and not sub["done"] and sub["seal"]!=seal,"wrong_scope")
            result = call("step",seal=sub["seal"])
            view = call("read",seal=sub["seal"],edition=ed,cursor=0)
            valid(result["done"][0]["crossing"]>=1 and any(
                [v["target"]["page"] for v in h["parts"]]==[n,n+1] and
                "".join("".join(v["exact"].split()) for v in h["parts"])==word
                for h in view["hits"]),"cross_page")
            decode(view,data,ed)
            details["swift_checks"] = details["resumes"]+1
            details["forced_boundary"] += 1
            pair = ids[:2]
            data.update(terms=words,editions=pair,spacing="exact")
            two = call("status")
            for _ in range(2):
                end = call("step",seal=two["seal"])
            valid(end["total"]==2 and end["done"]==[r for r in page["done"] if r["id"] in pair],
                  "pair_differs")
            details["pair"] = 2
            valid(app.live_scope(admin,ids)==frozen and read_locked(SHELF,SHA)==original,"changed_scope")
            details["p50_ms"] = sorted(elapsed)[28]
            details["p95_ms"] = sorted(elapsed)[55]
            details["max_ms"] = max(elapsed)
            details["peak_rss_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//2**20
            check()
            valid(code==[sha(Path(m.__file__)) for m in modules],"sources_changed")
            return dict(counts=dict(details),elapsed_ms=elapsed,hits=counts,shelf=SHA,
                        program=sha(Path(__file__)),code=code,mode=study,
                        binary=sha(root.parent/"MacOS/STLOperations") if signed else None,
                        human=None,published=False)
    mode="survey-package" if signed else "survey-source"
    print("mode",mode,flush=True)
    # A package has no model loader or online trial. Reuse the live protection checks,
    # without importing those applications through the book compilation entry point.
    os.umask(0o077)
    preflight.desk.verify_directory(preflight.BASE)
    probe=preflight.Probe()
    try:
        readings=preflight.reserve(probe,scheduled_pause,preflight.continuity,
                                   lambda check:scheduled_pause() is None,heavy=False)
    except (InterruptedError,OSError) as exc:
        preflight.desk.append(preflight.BASE,"context-session.deferred.jsonl",
                              dict(step=mode,generation_requested=False,heavy=False,
                                   **probe.pause_fields(exc)))
        raise SystemExit(42) from None
    print("ready",readings,flush=True)
    safe(lambda:packaged(mode,exercise))


if __name__ == "__main__":
    from argparse import ArgumentParser
    cli=ArgumentParser()
    cli.add_argument("--source",action="store_true",help="Source diagnostic only. No package claim.")
    if cli.parse_args().source:
        source_check()
    else:
        run()

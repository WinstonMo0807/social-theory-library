"""Verify the actual packaged route, source-bound Swift decoder and local file behavior.

No app installation. No real note written. The only saved example contains synthetic text.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from d2_chapter_budget import ChapterBudget
from d2_discourse_plan import safe, sha, valid
from d2_desk_decode import decode
from scholar.verify_desk import packaged


def check_swift(report, directory, check):
    """Feed the actual download type in memory. Exercise exclusive saving on synthetic data."""
    src = Path(__file__).resolve().parents[3]/"apps/stl-operations-macos/Sources/NotebookSelection.swift"
    program = directory/"test.swift"
    with program.open("x") as f:
        f.write(src.read_text())
        f.write(r"""
let raw = FileHandle.standardInput.readDataToEndOfFile()
let d = try JSONDecoder().decode(NotebookDownload.self, from: raw)
guard d.keys.count == 2, d.stamp.count == 64, d.keys.allSatisfy({ d.markdown.contains(" ^" + $0 + "\n") }),
      d.markdown.contains("机器工作稿"), d.markdown.contains("[[#^") else { exit(2) }
let example = URL(fileURLWithPath: "synthetic.md")
try NotebookSelection.save("synthetic", to: example)
let original = try String(contentsOf: example, encoding: .utf8)
guard original == "synthetic" else { exit(3) }
let alias = URL(fileURLWithPath: "alias.md")
try FileManager.default.createSymbolicLink(at: alias, withDestinationURL: example)
for destination in [example, alias, URL(fileURLWithPath: "bad.txt")] {
  do { try NotebookSelection.save("replace", to: destination); exit(4) }
  catch { continue }
}
""")
    check()
    p = subprocess.Popen(["xcrun","swift",str(program)],cwd=directory,stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    payload = json.dumps(report,ensure_ascii=False).encode()
    try:
        deadline = monotonic()+45
        while p.poll() is None:
            check()
            valid(monotonic()<deadline,"swift_timeout")
            try:
                p.communicate(payload,timeout=.4)
            except subprocess.TimeoutExpired:
                payload = None
        valid(p.returncode==0,"swift_notebook")
    finally:
        if p.poll() is None:
            import signal
            os.killpg(p.pid,signal.SIGTERM)
            p.wait(timeout=8)
    check()
    example = directory/"synthetic.md"
    valid(example.read_bytes()==b"synthetic" and example.stat().st_mode&0o777==0o600
          and (directory/"alias.md").is_symlink() and not (directory/"bad.txt").exists(),
          "file_semantics")
    return sha(src)


def exercise(check, store, study, directory):
    bundle = Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
    valid(study=="notebook" and bundle.name=="Resources" and bundle.parent.parent.suffix==".app",
          "expected_bundle")
    sys.path.insert(0,str(bundle))
    from django.contrib.auth import get_user_model
    from django.db import connection
    import operations_host as host
    import research_desk as api
    import sequence_desk
    import evidence_notes_desk
    from catalog.services.research import selected_notebook,reading_attribution,scope_evidence

    modules = (api,sequence_desk,evidence_notes_desk,selected_notebook,reading_attribution,scope_evidence)
    valid(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules),"outside_package")
    with connection.cursor() as cursor:
        cursor.execute("show transaction_read_only")
        valid(cursor.fetchone()[0]=="on","database_not_readonly")
    admin,reader = (get_user_model().objects.get(username="stl-test-"+role,is_active=True)
                    for role in ("admin","reader"))
    sample = ChapterBudget(store,host.sample)
    calls = 0
    def request(user,editions,**extra):
        nonlocal calls
        check()
        calls+=1
        sample.measure(calls,"notebook")
        payload = dict(op="researchDesk",discourse=True,section="continuous",view="sequence",
                       mode="book_review",focus="notebook",editions=editions,query="")
        return api.serve(user,dict(payload,**extra))

    shelf = request(admin,[])
    decode(shelf)
    pilots = sorted(r["id"] for r in shelf["shelf"] if r["pilot"])
    chosen = {}
    for ed in pilots:
        single = request(admin,[ed])
        decode(single)
        if single["blocks"]:
            chosen[ed] = single["blocks"][0]["id"]
        if len(chosen)==2:
            break
    valid(len(chosen)==2,"two_books_required")
    pair = list(chosen)
    together = request(admin,pair)
    decode(together)
    selection = dict(stamp=together["stamp"],keys=list(chosen.values()))
    payload = request(admin,pair,notebook=selection)
    valid(payload["keys"]==selection["keys"] and payload["stamp"]==selection["stamp"] and
          payload==request(admin,pair,notebook=selection),"changed_download")
    for user,editions,data in ((reader,pair,selection),(admin,pair[:1],selection),
                               (admin,pair,dict(selection,stamp="0"*64))):
        try:
            request(user,editions,notebook=data)
        except (PermissionError,ValueError):
            continue
        raise ValueError("unsafe_download")
    digest = check_swift(payload,directory,check)
    valid(request(admin,pair,notebook=selection)==payload,"changed_after_decode")
    return dict(counts=dict(books=len(pair),public=len(shelf["shelf"]),requests=calls,rejected=3,
                            synthetic_files=1,real_notes_saved=0),installed=False,academic_acceptance=None,
                binary=sha(bundle.parent/"MacOS/STLOperations"),
                swift=digest,code=[sha(Path(__file__)),*(sha(Path(m.__file__)) for m in modules)])


if __name__=="__main__":
    safe(lambda:packaged("notebook",exercise))

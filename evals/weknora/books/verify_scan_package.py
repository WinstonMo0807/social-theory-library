"""Exercise the private 68-page study in an already built candidate, never the installed app."""
from argparse import ArgumentParser
from collections import Counter
import os
from pathlib import Path
import subprocess
import sys


def run(checkpoint):
    root = Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
    if (root.name!="Resources" or root.parent.name!="Contents" or root.parent.parent.name!="STL-Review.app"
            or not root.is_relative_to(Path(os.environ["DEST"]).resolve())):
        raise ValueError("expected_isolated_candidate")
    subprocess.run(["codesign","--verify","--strict",str(root.parent.parent)],check=True)
    # The trial bootstrap imports compilation_status before setting up Django.
    sys.path.insert(0,str(root))
    import compilation_status
    from scholar.verify_desk import packaged, valid, sha, key
    from d2_desk_decode import decode

    def exercise(check,store,study,directory):
        sys.path.insert(0,str(root))
        from django.contrib.auth import get_user_model
        from django.db import connection
        import scan_page_desk as pages, scan_preview as pending, research_desk as app, sequence_desk
        from catalog.services.research import scan_worklist
        modules = (pages,pending,app,sequence_desk,compilation_status,scan_worklist)
        valid(all(Path(m.__file__).resolve().is_relative_to(root) for m in modules),"outside_candidate")
        with connection.cursor() as cursor:
            cursor.execute("show transaction_read_only")
            valid(cursor.fetchone()[0]=="on","not_readonly")
        admin,reader = [get_user_model().objects.get(is_active=True,username="stl-test-"+x)
                        for x in ("admin","reader")]
        state = pages.heads()
        valid(state[-1]["checkpoint"]==checkpoint,"wrong_list")
        branch,_ = pages.compilation(pages.latest())
        work = pages.current_worklist(branch,state)
        valid(work and work["supplement"] and key(work)==checkpoint,"not_linked")
        plan,_,manual = pending.linked_exceptions(work,pages.artifact)
        expected = {key([pages.VERSION,row["snapshot"],row]):row for row in work["pages"]}
        valid(len(expected)==len(work["pages"])==68,"wrong_study")
        request = dict(op="researchDesk",discourse=True,section="continuous",view="sequence",
                       mode="book_review",query="",focus="scan_pages")
        shelf = app.serve(admin,dict(request,editions=[]))
        decode(shelf)
        valid(not shelf["blocks"] and len({e["id"] for e in shelf["shelf"]})==len(shelf["shelf"])==58,
              "different_shelf")
        counts = Counter()
        seen = set()
        for item in shelf["shelf"]:
            current = item["id"]
            cursor = {}
            while True:
                check()
                result = app.serve(admin,dict(request,editions=[current],**cursor))
                check()
                decode(result)
                for card in result["blocks"]:
                    uid = card["id"]
                    valid(uid in expected and uid not in seen and card["proofs"]
                          and all(p["edition"]==current for p in card["proofs"])
                          and card["proofs"][0]["page"]==expected[uid]["number"]
                          and pending.LABEL not in card["text"],"changed_card")
                    seen.add(uid)
                    page = expected[uid]["page"]
                    if page in manual:
                        cause = plan["targets"][page]["reason"]
                        valid(card["text"].startswith(pending.MANUAL+"（"+pending.REASONS[cause]+"）"),
                              "wrong_exception")
                        counts[cause] += 1
                    else:
                        valid(not card["text"].startswith(pending.MANUAL),"unexpected_exception")
                following = result["cursor"]
                if not following:
                    break
                valid(following["edition"]==current and result["blocks"],"no_progress")
                cursor = dict(cursor=[following["ordinal"],current,following["stamp"]])
            valid(state==pages.heads(),"moved_heads")
        valid(seen==expected.keys() and counts==dict(empty_recognition=2,unsupported_frame=1),
              "different_coverage")
        try:
            app.serve(reader,dict(request,editions=[current]))
        except PermissionError:
            counts["denied"] = 1
        else:
            raise ValueError("reader_access")
        valid(state==pages.heads() and pages.compilation(pages.latest())[0]==branch,"changed_source")
        return dict(counts=dict(**counts,editions=len(shelf["shelf"]),pages=len(seen)),work=checkpoint,
                    installed=False,publication=False,approved=None,binary=sha(root.parent/"MacOS/STLOperations"),
                    code=[sha(Path(m.__file__)) for m in modules],test=sha(Path(__file__)))
    packaged("scan-review",exercise)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("checkpoint")
    run(cli.parse_args().checkpoint)

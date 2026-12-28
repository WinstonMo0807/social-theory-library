"""Use only the signed candidate's reader paths and a read-only transaction. Save no page URLs."""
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
    from scholar.verify_desk import packaged, valid, sha

    def exercise(check,store,study,directory):
        sys.path.insert(0,str(root))
        from django.contrib.auth import get_user_model
        from django.db import connection
        import wiki_review_desk as history, wiki_increment_desk as current, compiled_sources_desk as sources
        from catalog.services.research import worksheet_evidence
        from books.verify_wiki_history_desk import controls
        import weknora_control as wk
        from unittest.mock import patch
        from time import monotonic
        modules=(history,current,sources,compilation_status,worksheet_evidence,wk)
        valid(all(Path(m.__file__).resolve().is_relative_to(root) for m in modules),"outside_candidate")
        with connection.cursor() as cursor:
            cursor.execute("show transaction_read_only")
            valid(cursor.fetchone()[0]=="on","not_readonly")
        admin,reader=[get_user_model().objects.get(is_active=True,username="stl-test-"+name)
                      for name in ("admin","reader")]
        def stopped():
            valid(not set(wk.jobs()).intersection(wk.PORTS)
                  and not any(wk.probe(k) for k in wk.PORTS),"unexpected_service")
        stopped()
        counts=Counter()
        check()
        old=dict(op="wikiHistory")
        started=monotonic()
        first=history.inspect(admin,old)
        counts["old_ms"]=round(1000*(monotonic()-started))
        valid(first["matched"] and first["versions"]==11 and first["links"]==153
              and not first["publication"] and not first["live"],"missing_history")
        counts.update(previous=11,previous_links=first["links"])
        req=dict(op="wikiIncrement")
        def denied(user=admin,request=req,error=ValueError):
            check()
            try:
                current.resolve(user,request)
            except error:
                counts["denied"]+=1
                return
            raise RuntimeError("unexpected_access")
        controls(history,admin,reader,old)
        counts["previous_controls"]=9
        if not checkpoint:
            valid(not current.last(current.BASE/current.STATUS),"already_linked")
            denied()
        else:
            goal=current.last(current.BASE/current.STATUS)
            valid(goal["checkpoint"]==checkpoint,"wrong_pointer")
            proof=current.artifact(checkpoint)
            details=current.artifact(proof["seal"])
            started=monotonic()
            response=current.resolve(admin,req)
            counts["current_ms"]=round(1000*(monotonic()-started))
            valid(set(response)=={"kb","slug","summary"} and response["kb"]==first["kb"]
                  and response["slug"]!=first["slug"] and
                  response["slug"]=="stl-d2-auto-"+details["selection"][:24]
                  and str(details["results"]["added"]) in response["summary"],"wrong_destination")
            counts.update(versions=6,links=details["results"]["stages"][-1]["links"],
                          current=details["results"]["current"],added=details["results"]["added"])
            denied(reader,error=PermissionError)
            denied(admin,dict(req,slug="other"))
            with patch.object(current,"last",return_value={}):
                denied()
            with patch.object(current,"receipts",side_effect=ValueError("missing_ack")):
                denied()
            with patch.object(sources,"eligible",return_value=set()):
                denied()
            origin=current.live_scope
            def replaced(user,editions):
                actor,statuses,items=origin(user,editions)
                return actor,statuses,[dict(items[0],revision="changed")]
            with patch.object(current,"live_scope",side_effect=replaced):
                denied()
            with patch.object(current,"last",side_effect=[goal,{}]):
                denied()
            with patch.object(sources,"current_operator",side_effect=[admin,admin,PermissionError()]):
                denied(error=PermissionError)
            check()
            valid(current.resolve(admin,req)==response and history.inspect(admin,old)==first,"changed_after_tests")
        stopped()
        return dict(counts=dict(counts),checkpoint=checkpoint,installed=False,production=False,
                    binary=sha(root.parent/"MacOS/STLOperations"),code=[sha(Path(m.__file__)) for m in modules],
                    test=sha(Path(__file__)))
    packaged("wiki-increment-package",exercise)


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("--proof")
    run(cli.parse_args().proof)

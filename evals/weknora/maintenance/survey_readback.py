"""Reopen every screen from a finished source or signed bundle survey. Never run a scan or write grades."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sqlite3
import sys
from time import monotonic
from unittest.mock import patch

APP = Path(__file__).resolve().parents[3]/"apps/stl-operations-macos"


def signed_binary(root):
    import hashlib
    if not (root.parts[-3:]==("STL-Review.app","Contents","Resources") and
            root==Path(os.environ["ST"]).resolve() and
            root.is_relative_to(Path(os.environ["DEST"]).resolve())):
        raise ValueError("wrong_bundle")
    subprocess.run(["codesign","--verify","--strict",str(root.parent.parent)],check=True)
    return hashlib.sha256((root.parent/"MacOS/STLOperations").read_bytes()).hexdigest()


def bootstrap():
    cli=ArgumentParser()
    cli.add_argument("source")
    cli.add_argument("receipt")
    cli.add_argument("--package",action="store_true")
    args=cli.parse_args()
    args.root,args.binary=APP,None
    if args.package:
        args.root=Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
        args.binary=signed_binary(args.root)
    else:
        if os.environ.get("QUALIFIER_PACKAGE") or Path(os.environ["ST"]).resolve()!=APP.parents[1]:
            raise ValueError("source_only")
        sys.path.insert(0,str(APP/"api/catalog/services"))
    sys.path.insert(0,str(args.root))
    # The shared trial modules also import compilation_status. Bind the verified copy first.
    import compilation_status, operations_host, reading_conditions
    return args


if __name__=="__main__":
    args=bootstrap()

from books import verify_survey
from contexts import preflight, session
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_four import summary
from scholar.verify_desk import packaged

def intersecting_groups(spans):
    """Count overlapping hit groups in one edition. Never change the underlying term positions."""
    count = 0
    edge = None
    for first,last in sorted(spans):
        valid(first<last,"invalid_span")
        if edge is None or first>=edge:
            count += 1
        edge = max(edge,last) if edge else last
    return count


# The only earlier source-only report supported here predates the broker import.
# Preserve its exact identity, including the original verifier. Never upgrade it to a package.
PREVIOUS=("scholar-desk-mwxqxbd3","fe2674ed0019b313967b1179291118f19ba4856e5190ace236d06bce4a86183b",
          "53a32b7ff68550b55b1853a116dad2f96ad9a5fd7945774194cc88834651ff3e")


def seed(name,receipt,binary=None):
    valid(re.fullmatch("scholar-desk-[a-z0-9_]+",name) and re.fullmatch("[a-f0-9]{64}",receipt),
          "invalid_source")
    directory = BASE/name
    desk.verify_directory(directory)
    desk.verify_directory(directory/"survey")
    path = directory/"metrics.json"
    valid(not path.is_symlink() and path.is_file() and path.stat().st_size<100000
          and not path.stat().st_mode & 0o077,"invalid_metrics")
    data = json.loads(path.read_bytes())
    old=binary is None and (name,receipt,data["program"])==PREVIOUS
    valid(key(data)==receipt and data["mode"]==("survey-source" if binary is None else "survey-package")
          and data["binary"]==binary and data["human"] is None and data["published"] is False
          and data["counts"]["editions"]==58 and
          (old or data["program"]==sha(Path(verify_survey.__file__))),"wrong_control")
    return directory/"survey",data


def run(args,check,store,study,folder):
    from django.contrib.auth import get_user_model
    from django.db import connection
    from readonly import g
    from d2_inventory import SHA, SHELF, read_locked
    from catalog.models import RevisionPage
    from catalog.services import academic_reading
    from catalog.services.retrieval import word_survey, academic_exact

    def watch():
        check()
        if reading_conditions.broker(waiting=True)!="idle" or not preflight.continuity():
            raise InterruptedError("foreground")

    sys.path.insert(0,str(args.root))
    import survey_desk as app, research_desk as ui, operations_host, compilation_status, reading_conditions
    modules=(app,ui,word_survey,academic_exact,academic_reading,operations_host,compilation_status)
    src,report=seed(args.source,args.receipt,args.binary)
    if args.binary is not None or (args.source,args.receipt,report["program"])!=PREVIOUS:
        modules+= (reading_conditions,)
    if args.binary is not None:
        valid(all(Path(m.__file__).resolve().is_relative_to(args.root) for m in modules),"mixed_runtime")
    valid(report["shelf"]==SHA and report["code"]==[sha(Path(m.__file__)) for m in modules],"changed_program")
    watch()
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        valid(cur.fetchone()[0]=="on","not_readonly")
    actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
    shelf=read_locked(SHELF,SHA)
    ids=[v["edition"] for v in shelf["items"]]
    scope=app.live_scope(actor,ids)
    principal,statuses,items=scope
    valid(len(items)==58 and str(g.pk)==shelf["generation"] and all(
          item.items()<=full.items() for item,full in zip(items,sorted(shelf["items"],key=lambda v:v["edition"]))),
          "wrong_shelf")
    forms=["社会行动","社會行動","社会行为","有意义的行动","social action",
           "理想类型","理想型","官僚制","官僚制度","bureaucracy","未见词形对照QX927435"]
    data=dict(editions=ids,terms=forms,spacing="exact",question="查验不同词形的原文分布")
    seal=word_survey.plan(principal,items,data["question"],forms,data["spacing"])
    previous=src/(seal+".sqlite3")
    valid(previous.is_file() and not previous.is_symlink() and previous.stat().st_uid==os.getuid()
          and previous.stat().st_nlink==1 and not previous.stat().st_mode & 0o077,"invalid_progress")
    digest=sha(previous)
    progress=folder/"survey"
    progress.mkdir(mode=0o700)
    with closing(sqlite3.connect(previous.as_uri()+"?mode=ro",uri=True)) as db, \
            closing(sqlite3.connect(progress/previous.name)) as new:
        db.execute("PRAGMA trusted_schema=OFF")
        valid(db.execute("SELECT stamp FROM identity").fetchall()==[(seal,)]
              and db.execute("SELECT count(*) FROM reviews").fetchone()==(0,),"not_control")
        db.backup(new)
    decode=verify_survey.make_decoder(folder,check)
    counts,elapsed,individual=Counter(),[],[0]*len(forms)
    with patch.object(app,"ROOT",progress):
        def call(mode,**extra):
            watch()
            started=monotonic()
            result=ui.serve(actor,dict(op="researchDesk",survey=dict(data,mode=mode,**extra)))
            if mode=="read":
                elapsed.append(round(1000*(monotonic()-started),3))
            watch()
            return result

        status=call("status")
        valid(status["seal"]==seal and len(status["done"])==58 and not status["hits"],"wrong_progress")
        for number,(item,row) in enumerate(zip(items,status["done"],strict=True),1):
            ed=item["edition"]
            valid(row["id"]==ed and not row["reviewed"],"wrong_row")
            spans=[]
            counts["editions"]+=1
            counts["editions_without_matches"]+=not row["total"]
            counts["blank_editions"]+=bool(row["blank"])
            counts["blank_on_no_hit_editions"]+=row["blank"] if not row["total"] else 0
            for cursor in range(0,row["total"],app.LIMIT):
                page=call("read",seal=seal,edition=ed,cursor=cursor)
                valid(page["done"]==status["done"] and page["seal"]==seal,"state_changed")
                decode(page,data,ed,cursor)
                counts["screens"]+=1
                numbers={p["target"]["page"] for h in page["hits"] for p in h["parts"]}
                pages={s.page_number:s for s in RevisionPage.objects.filter(
                    document_revision_id=item["rev"],page_number__in=numbers)}
                valid(set(pages)==numbers,"missing_page")
                for hit in page["hits"]:
                    proof=[]
                    exact=[]
                    across=[]
                    for p in hit["parts"]:
                        n=p["target"]["page"]
                        page_row=pages[n]
                        text=page_row.text
                        a,b=p["start"],p["end"]
                        valid(p["target"]["revision"]==item["rev"] and p["target"]["asset"]==item["asset"]
                              and p["id"]==str(page_row.pk) and (page_row.printed_label or "")==p["label"]
                              and 0<=a<b<=len(text) and text[a:b]==p["exact"]
                              and text[max(0,a-84):a]==p["before"] and text[b:b+84]==p["after"]
                              and (not across or n==across[-1]+1 and a==0 and proof[-1][2]==len(pages[n-1].text)),
                              "mismatched_page")
                        exact.append(text[a:b])
                        across.append(n)
                        proof.append((str(page_row.pk),a,b,app.digest(text[a:b])))
                    form=hit["form"]
                    valid("".join(exact)==forms[form] and app.digest([item["rev"],proof])==hit["proof"]
                          and not hit["grade"] and hit["version"]==0,"wrong_proof")
                    individual[form]+=1
                    counts.update(hits=1,parts=len(exact),crossing=int(len(exact)>1))
                    spans.append(((across[0],proof[0][1]),(across[-1],proof[-1][2])))
            counts["groups"]+=intersecting_groups(spans)
            if number%8==0 or number==58:
                print("reopened",number,counts["hits"],flush=True)
        valid(status==call("status") and individual==report["hits"] and
              counts["crossing"]==report["counts"]["crossing"] and digest==sha(previous)
              and app.live_scope(actor,ids)==scope,"inconsistent")
    counts["peak_rss_mib"]=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//2**20
    print("ipc_ms",summary(elapsed),flush=True)
    if args.binary is not None:
        valid(signed_binary(args.root)==args.binary,"changed_binary")
    return dict(counts=dict(counts),source=args.receipt,mode=study,binary=args.binary,program=sha(Path(__file__)),
                published=False,judgments=None,elapsed_ms=elapsed)


if __name__=="__main__":
    valid(BASE.resolve()==Path(os.environ["DEST"]).resolve(),"wrong_base")
    import reading_conditions
    valid(Path(reading_conditions.__file__).resolve()==args.root/"reading_conditions.py","wrong_broker")
    def paused():
        return None if reading_conditions.broker(waiting=True)=="idle" else "scheduler_paused"
    try:
        preflight.reserve(session.Probe(),paused,preflight.continuity,lambda check:not paused(),heavy=False)
    except InterruptedError:
        desk.append(BASE,"context-session.deferred.jsonl",
                    dict(step="survey-readback",generation_requested=False,reason="paused"))
        raise SystemExit(42)
    mode="package-readback" if args.package else "source-readback"
    session.safe(lambda:packaged(mode,lambda *a:run(args,*a)))

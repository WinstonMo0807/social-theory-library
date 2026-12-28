"""Source and signed checks of the existing Mac page-review route. Never record titles or raw text."""
from argparse import ArgumentParser
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from time import monotonic,sleep
from unittest.mock import patch

def verify_package(folder):
    if not (folder.parts[-3:]==("STL-Review.app","Contents","Resources")
            and folder==Path(os.environ["ST"]).resolve()
            and folder.is_relative_to(Path(os.environ["DEST"]).resolve())):
        raise ValueError("isolated_candidate_only")
    subprocess.run(["codesign","--verify","--strict",str(folder.parent.parent)],check=True)


def bootstrap():
    parser=ArgumentParser()
    parser.add_argument("--package",action="store_true")
    if not parser.parse_args().package:
        if os.environ.get("QUALIFIER_PACKAGE") or Path(os.environ["ST"]).resolve()!=Path(__file__).resolve().parents[3]:
            raise ValueError("source_only")
        return None
    folder=Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
    verify_package(folder)
    sys.path.insert(0,str(folder))
    import compilation_status,operations_host,reading_conditions
    return folder


if __name__=="__main__":
    package=bootstrap()


from contexts import session,preflight
from contexts.batch_guard import BatchGuard
from d2_discourse_plan import key,sha,valid
from d2_ordered_wiki import sources


def run(check,store,root=None):
    if root:
        sys.path.insert(0,str(root))
    import chapter_catalog as panel,research_desk
    from catalog.services.academic_wiki import page_link
    from django.contrib.auth import get_user_model
    folder=root or Path("apps/stl-operations-macos").resolve()
    valid(all(Path(m.__file__).resolve().parent==folder for m in (panel,research_desk)),"different_runtime")
    if root:
        import chapter_thread_desk,compilation_status,operations_host,reading_conditions
        from catalog.services import academic_wiki
        from catalog.services.retrieval import correction_history
        modules=(panel,research_desk,chapter_thread_desk,compilation_status,operations_host,
                 reading_conditions,academic_wiki,correction_history)
        valid(all(Path(m.__file__).resolve().is_relative_to(root) for m in modules),"mixed_runtime")
        binary=root.parent/"MacOS/STLOperations"
        signature=[sha(Path(m.__file__)) for m in modules]+[sha(binary)]
    if root:
        from django.db import connection
        from d2_inventory import SHA,SHELF,read_locked
        from readonly import g
        with connection.cursor() as cur:
            cur.execute("show transaction_read_only")
            valid(cur.fetchone()==("on",),"not_readonly")
        saved=read_locked(SHELF,SHA)
        items=saved["items"]
        ids=[item["edition"] for item in items]
        valid(len(set(ids))==len(items)==58 and str(g.pk)==saved["generation"],"wrong_shelf")
        catalogue=panel.read("discourse-1/chapter-catalog.json",panel.MANIFEST)["editions"]
        actor=get_user_model().objects.get(username="stl-test-admin",is_active=True)
        def fresh():
            check()
            access,live=panel.allowed(panel.current_operator(actor),catalogue,ids)
            valid(all(i["access"] in access and live[i["edition"]].items()<=i.items()
                      for i in items),"changed_source")
        fresh()
    else:
        items,_,_,_,_,_,_,fresh=sources(check)
    books={r["edition"]:r for r in items}
    manifest=panel.artifact(panel.ORIGINAL_GAPS)
    first=panel.read("discourse-1/chapter-gaps.json",panel.GAPS)
    entries={ed:(k,h) for ed,k,h in first["entries"]}
    valid(entries.keys()==manifest["editions"].keys() and manifest["prior"]==panel.GAPS,"missing_page")
    users=get_user_model().objects.filter(is_active=True)
    admin,reader=[users.get(username=name) for name in ("stl-test-admin","stl-test-reader")]
    times=[]
    def fetch(who,eds,q=""):
        check()
        started=monotonic()
        value=research_desk.serve(who,dict(op="researchDesk",section="atlas",gaps=True,
                                discourse=True,query=q,editions=eds))
        times.append(round(1000*(monotonic()-started),2))
        check()
        valid(value["stamp"]==panel.GAPS,"changed_baseline")
        return value["blocks"]
    valid(not fetch(admin,[]),"empty_scope")
    keys=list(entries)+[ed for ed in books if ed not in entries]
    denied=0
    def refuse(callback):
        nonlocal denied
        try:
            callback()
        except (PermissionError,ValueError):
            denied+=1
        else:
            raise AssertionError("unsafe")
    for who,eds,q in ((reader,keys[:1],""),(admin,keys[:3],""),(admin,keys[:1]*2,""),
                      (admin,keys[:1],"#unknown")):
        refuse(lambda:fetch(who,eds,q))
    original=panel.artifact
    def wrong(k,*a):
        r=original(k,*a)
        return dict(r,snapshot="changed") if k==manifest["editions"][keys[0]] else r
    with patch.object(panel,"artifact",wrong):
        refuse(lambda:fetch(admin,keys[:1]))
    filters=Counter()
    shown=0
    for j in range(0,58,2):
        pair=keys[j:j+2]
        expected={}
        for ed in pair:
            if ed in entries:
                for row in original(*entries[ed])["rows"]:
                    if not row["control"]:
                        expected[ed,row["n"]]=row
        baseline={}
        for block in fetch(admin,pair):
            p,=block["proofs"]
            ed,n=p["edition"],p["page"]
            row=expected[ed,n]
            edition=books[ed]
            valid(ed in pair and not p["exact"] and p["voice"]=="仅有页级定位" and
                  p["url"]==page_link(dict(asset=edition["asset"],rev=edition["rev"],
                       segments=[dict(page_number=n)])) and (ed,n) not in baseline and
                  (not row["glyphs"] or str(row["glyphs"]) in block["text"]),"changed_link")
            baseline[ed,n]=block
        valid(baseline.keys()==expected.keys(),"missing_page")
        shown+=len(baseline)
        if expected:
            matches={"#文字层":"", "#重复":"文字层与同版", "#前后有文":"前后有文字的是",
                     "#浅色":"灰度变化","#采样全白":"灰度采样全白"}
            for flag,marker in matches.items():
                wanted=[v for p,v in baseline.items() if
                        (bool(expected[p]["glyphs"]) if not marker else marker in v["text"])]
                valid(wanted==fetch(admin,pair,flag),"wrong_filter")
                filters[flag]+=len(wanted)
            ed,n=next(iter(baseline))
            valid(fetch(admin,[ed],str(n))==[baseline[ed,n]],"page_lookup")
        if j%6==4:
            fresh()
            sleep(.5)
    fresh()
    ordered=sorted(times)
    valid(shown==216 and list(filters.values())==[8,7,208,25,31] and denied==5,"different_counts")
    summary=dict(index=panel.ORIGINAL_GAPS,code=[sha(Path(__file__)),*signature] if root else [sha(f) for f in (
                 Path(__file__),Path(panel.__file__),Path(research_desk.__file__),folder/"Sources/ResearchDesk.swift")],
                 editions=58,pages=shown,calls=len(times),denied=denied,counts=dict(filters),
                 p50=ordered[len(times)//2],p95=ordered[(95*len(times)+99)//100-1],
                 signed=root is not None,visual_confirmation=None)
    fresh()
    if root:
        verify_package(root)
        valid(signature==[sha(Path(m.__file__)) for m in modules]+[sha(binary)],"changed_package")
    if root:
        return dict(counts=dict(pages=shown,calls=len(times),denied=denied,editions=len(items)),
                    summary=summary,binary=signature[-1],published=False)
    store.put(key(summary),summary)
    valid(store.get(key(summary))==summary,"receipt")
    fresh()
    print("checked",key(summary),len(times),shown,summary["p50"],summary["p95"],dict(filters),denied)


if __name__=="__main__":
    if package is None:
        from books.verify_annotated_queue import Foreground
        preflight.main(False)
        stage="original-page-review"
    else:
        from reading_conditions import broker
        preflight.desk.verify_directory(preflight.BASE)
        class Foreground(session.Probe):
            def read(self):
                state=super().read()
                if state==1 and monotonic()>=getattr(self,"due",0):
                    if broker(waiting=True)!="idle" or not preflight.continuity():
                        self.reason="foreground"
                        return "held"
                    self.due=monotonic()+1
                return state
        stage="original-page-package"
        try:
            preflight.reserve(Foreground(),lambda:None,preflight.continuity,
                              lambda check:broker(waiting=True)=="idle",heavy=False)
        except InterruptedError:
            session.desk.append(session.BASE,"context-session.deferred.jsonl",
                                dict(step=stage,generation_requested=False,reason="paused"))
            raise SystemExit(42)
    if package:
        from scholar.verify_desk import packaged
        with patch.object(session,"Probe",Foreground):
            session.safe(lambda:packaged(stage,lambda check,store,*_:run(check,store,package)))
    else:
        with patch.object(session,"Probe",Foreground),patch.object(session,"TrialGuard",BatchGuard):
            session.safe(lambda:session.protected(stage,False,run))

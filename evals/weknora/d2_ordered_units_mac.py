"""Verify the signed bundle against authorized original pages and the private shelf audit."""
from collections import Counter
from pathlib import Path
from time import monotonic,time_ns
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
import json
import os
import traceback

from pressure_guard import TrialGuard


def verify(base,root,monitor):
    from readonly import g
    from d2_desk_decode import decode
    from django.contrib.auth import get_user_model
    from django.db import connection
    from catalog.models import RevisionPage
    from catalog.services.academic_reading import ensure,digest
    import compilation_status as console
    import research_desk as desk
    import ordered_units_desk as view
    with connection.cursor() as db:
        db.execute("show transaction_read_only")
        ensure(db.fetchone()[0]=="on","database")
    ensure(root.name=="Resources" and root.parent.parent.suffix==".app" and
           all(Path(m.__file__).resolve().is_relative_to(root)
               for m in (view,desk,view.oc,view.follow,console,view.follow.links)),"outside")
    def check():
        monitor.check()
        if console.request(base)!="release":
            raise InterruptedError
    check()
    manifest=view.read("discourse-1/chapter-catalog.json",view.MANIFEST)["editions"]
    page,log,report,*_=view.current()
    receipt=view.read(os.environ["UNIT_AUDIT"],os.environ["UNIT_SEAL"])
    ensure(receipt["snapshot"]==page["checkpoint"],"expired")
    actors=get_user_model().objects.filter(is_active=True)
    admin=actors.get(username="stl-test-admin")
    reader=actors.get(username="stl-test-reader")
    counts=Counter()
    timings={"units":[],"unit_links":[],"unit_first":[],"unit_reviews":[]}
    timings.update(range_words=[],range_paths=[],section_notes=[],argument_compare=[],chapter_lookups=[],chapter_threads=[])
    raw=dict(op="researchDesk",discourse=True,section="continuous",view="sequence",query="",mode="units")
    def deny(eds,actor=admin,**kw):
        check()
        try:
            desk.serve(actor,dict(raw,editions=eds,**kw))
        except (ValueError,PermissionError):
            counts.update(rejected=1)
        else:
            raise AssertionError
    auth=view.authorized_volume
    def inspect(eds,**kw):
        check()
        req=dict(raw,editions=eds,**kw)
        seen=[]
        def load(item,*args):
            ensure(item["edition"] in eds,"wrong_scope")
            seen.append(item["edition"])
            return auth(item,*args)
        start=monotonic()
        with patch.object(view,"authorized_volume",side_effect=load):
            data=desk.serve(admin,req)
        timings[req["mode"]].append(round(1000*(monotonic()-start)))
        decode(data)
        counts.update(decoded=1)
        ensure(set(seen)<=set(eds) and len(seen)==len(set(seen)),"repeated_read")
        pages={}
        for block in data["blocks"]:
            check()
            per_role={}
            for ref in block["proofs"]:
                ed=ref["edition"]
                ensure(ed in eds,"foreign_page")
                n=ref["page"]
                src=manifest[ed]["source"]
                url=urlsplit(ref["url"])
                ensure(url.hostname=="books.winstonmo.com" and url.scheme=="https" and
                       url.path=="/reader/"+src["asset"] and parse_qs(url.query)==dict(page=[str(n)],
                       revision=[src["rev"]]),"reader_path")
                if (ed,n) not in pages:
                    actual=RevisionPage.objects.get(document_revision_id=src["rev"],page_number=n)
                    ensure(actual.content_hash==digest(actual.text),"revised")
                    pages[ed,n]=actual.text
                a,b=ref["start"],ref["end"]
                ensure(0<=a<b<=len(pages[ed,n]) and pages[ed,n][a:b]==ref["exact"],"different_words")
                per_role[ref["role"]]=per_role.get(ref["role"],"")+ref["exact"]
                counts.update(segments=1)
            if req["mode"]=="unit_links":
                ensure(per_role["出发原词"]==per_role["相同写法"] and
                       per_role["出发原词"] in per_role["出发依据"] and
                       per_role["相同写法"] in per_role["另处原句"] and
                       per_role["另处提示"] in per_role["另处原句"] and
                       set(eds)=={p["edition"] for p in block["proofs"]},"bad_pair")
                counts.update(pairs=1)
            elif "机器工作稿" in block["kind"]:
                ensure("发言归属未确认" in block["text"] and
                       any("依据提议" in label for label in per_role),"no_support")
        return data

    first=inspect([])
    other=inspect([],mode="unit_links")
    eds=[v["id"] for v in first["shelf"]]
    targets=[v["id"] for v in other["shelf"] if v["id"] not in eds]
    ensure(set(eds)==report["books"].keys() and len(eds)+len(targets)==58 and
           not first["blocks"] and not other["blocks"],"shelf")
    if os.environ.get("THREAD_ONLY")=="1":
        from d2_chapter_threads_mac import exercise
        focused=exercise(root,view,inspect,deny,eds,reader,targets,check)
        result=dict(stamp=page["checkpoint"],scope="chapter_threads_only",threads=focused,
                    counts=dict(counts),ms=timings,package=root.parent.parent.parent.name)
        with (base/("chapter-threads-mac-"+str(time_ns())+".json")).open("x") as f:
            json.dump(result,f)
            print(Path(f.name).name,result["counts"],focused,flush=True)
        return
    if os.environ.get("LOOKUP_ONLY")=="1":
        from d2_chapter_lookups_mac import exercise
        focused=exercise(root,view,inspect,deny,eds,reader,targets,check)
        result=dict(stamp=page["checkpoint"],scope="chapter_lookups_only",lookups=focused,
                    counts=dict(counts),ms=timings,package=root.parent.parent.parent.name)
        with (base/("chapter-lookup-mac-"+str(time_ns())+".json")).open("x") as f:
            json.dump(result,f)
            print(Path(f.name).name,result["counts"],focused,flush=True)
        return
    deny(eds[:1],reader)
    deny(eds[:3])
    deny(eds[:1]*2)
    deny(targets[:1])
    deny(eds[:1],query="z"*501)
    deny(eds[:1],confirm=True)
    deny(["unknown"],mode="unit_links")
    ensure(not inspect(targets[:1],mode="unit_links")["blocks"],"missing_seed")
    filters={"范围待核":"missing_scope","限定待核":"omissions","单句补读":"retry_proposals"}
    for ed in eds:
        found,seen=0,set()
        expected={label:set() for label in filters}
        ans=inspect([ed])
        while True:
            for block in ans["blocks"]:
                ensure(block["id"] not in seen,"repeat")
                seen.add(block["id"])
                found+=int("机器工作稿" in block["kind"])
                if "机器工作稿" in block["kind"]:
                    for label,field in filters.items():
                        if any(line.startswith(label+" · ") for line in block["text"].splitlines()):
                            counts.update([field])
                            expected[label].add(block["id"])
            p=ans.get("cursor")
            if not p:
                break
            cursor=[p["ordinal"],p["edition"],p["stamp"]]
            if not counts["cursor"]:
                deny([ed],query="change",cursor=cursor)
                deny([ed],mode="unit_links",cursor=cursor)
            counts.update(cursor=1)
            ans=inspect([ed],cursor=cursor)
        ensure(found==report["books"][ed]["counts"]["proposals"],"missing_units")
        for label,matching in expected.items():
            actual=set()
            filtered=inspect([ed],query=label)
            while True:
                for block in filtered["blocks"]:
                    ensure(block["id"] not in actual,"duplicate_filtered_block")
                    actual.add(block["id"])
                page_filter=filtered.get("cursor")
                if not page_filter:
                    break
                after=[page_filter[key] for key in ("ordinal","edition","stamp")]
                filtered=inspect([ed],query=label,cursor=after)
            ensure(actual==matching,"review_filter")
            counts.update(filters=1)
        counts.update(proposals=found,origins=1)
        inspect([ed],mode="unit_links")
    for field in ("missing_scope","omissions","retry_proposals"):
        ensure(counts[field]==receipt["audit"].get(field,0),"incorrect_review_flags")
    for a,b,uid in receipt["samples"][:3]:
        data=inspect([b,a],mode="unit_links")
        ensure(data["blocks"],"missing_cross")
        pair=data["blocks"][0]
        literal="".join(p["exact"] for p in pair["proofs"] if p["role"]=="相同写法")
        ensure(pair["id"] in {v["id"] for v in inspect([a,b],query=literal,mode="unit_links")["blocks"]},"literal")
        counts.update(two=1)
    actor=view.current_operator
    with patch.object(view,"current_operator",side_effect=[actor(admin),PermissionError()]):
        deny(eds[:1])
    check()
    result=dict(stamp=page["checkpoint"],counts=dict(counts),ms=timings)
    if os.environ.get("LOOKUP_CHECKPOINT"):
        from d2_chapter_lookups_mac import exercise
        result["lookups"]=exercise(root,view,inspect,deny,eds,reader,targets,check)
        result["counts"]=dict(counts)
        print(result["lookups"],flush=True)
    if os.environ.get("COMPARE_CHECKPOINT"):
        from d2_argument_comparison_mac import exercise
        result["comparison"]=exercise(root,view,inspect,deny,eds,reader,targets,check)
        result["counts"]=dict(counts)
        print(result["comparison"],flush=True)
    if os.environ.get("REVIEW_CHECKPOINT"):
        from d2_ordered_judgment_mac import exercise
        result["review"]=exercise(root,view,inspect,deny,eds,reader,targets,page,report,check)
        result["counts"]=dict(counts)
    if os.environ.get("RANGE_AUDIT"):
        from d2_argument_ranges_mac import exercise
        result["ranges"]=exercise(root,view,inspect,deny,eds,reader,targets,page,check)
        result["counts"]=dict(counts)
        print(result["ranges"],flush=True)
    if os.environ.get("SECTION_AUDIT"):
        from d2_section_notebook_mac import exercise
        result["sections"]=exercise(root,view,inspect,deny,eds,reader,targets,page,check)
        result["counts"]=dict(counts)
        print(result["sections"],flush=True)
    with (base/("ordered-units-mac-"+str(time_ns())+".json")).open("x") as f:
        json.dump(result,f)
        print(Path(f.name).name,result["counts"],result.get("review"),flush=True)


if __name__=="__main__":
    base=Path.home()/".local/share/stl/weknora-standard/d2-20261225"
    try:
        with TrialGuard(base,"ordered-units-mac") as guard:
            verify(base,Path(os.environ["ST"]).resolve(),guard)
    except Exception as exc:
        print(type(exc).__name__,[(Path(t.filename).name,t.lineno)
              for t in traceback.extract_tb(exc.__traceback__)[-7:]])
        raise SystemExit(42 if isinstance(exc,InterruptedError) else 1)

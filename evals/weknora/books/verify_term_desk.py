"""Probe the packaged comparison picker and verify the source on each side independently."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic
from unittest.mock import patch


def exercise(check, checkpoint, bundle, focus):
    from readonly import g
    from django.db import connection
    from django.contrib.auth import get_user_model
    from catalog.services.academic_reading import digest,ensure
    from catalog.services.research import reading_terms as rt,reading_echoes as echo,scan_dependencies
    from catalog.services.academic_wiki import page_link
    from catalog.models import RevisionPage
    from d2_desk_decode import decode
    import research_desk as app
    import book_review_desk as ui

    def sha(m):
        path = Path(m.__file__).resolve()
        ensure(path.is_relative_to(bundle),"not_packaged")
        return sha256(path.read_bytes()).hexdigest()
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        ensure(cur.fetchone()[0]=="on","not_readonly")
    basis = ui.artifact(checkpoint)
    head,receipt = ui.compilation(ui.latest())
    ensure(basis["code"]==[sha(ui),sha(rt)] and sha(app) and basis["source"]==head["checkpoint"]
           and basis["knowledge"]==ui.last(ui.BASE/ui.book_review.STATUS)["checkpoint"]
           and basis["layout"]==ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]
           and basis["vocabulary"]==ui.term_guide()[2].fingerprint and not basis["publication"]
           and basis["academic_acceptance"] is None and focus=="terms","wrong_inputs")
    users = get_user_model().objects.filter(is_active=True)
    admin,reader = (users.get(username="stl-test-"+name) for name in ("admin","reader"))
    manifest = ui.read("discourse-1/chapter-catalog.json",ui.MANIFEST)["editions"]
    ordered = {ui.artifact(v)["ordinal"]:k for k,v in receipt["books"].items()}
    scope = set(ordered.values())
    stats,timings,seen = Counter(),[],set()
    req = dict(op="researchDesk",discourse=True,view="sequence",section="continuous",
               mode="book_review",focus=focus,query="")

    def reject(user,selected,**extra):
        check()
        try:
            app.serve(user,dict(req,editions=selected,**extra))
        except (ValueError,PermissionError) as exc:
            ensure(str(exc)!="held","held")
            stats["denied"] += 1
            return
        raise ValueError("not_denied")

    def get(pair,**extra):
        check()
        original = ui.authorized_volume
        opened = []
        def limited(item,*args):
            ensure(len(pair)==2 and item["edition"] in pair,"outside_pair")
            opened.append(item["edition"])
            return original(item,*args)
        with patch.object(ui,"authorized_volume",side_effect=limited):
            begin = monotonic()
            value = app.serve(admin,dict(req,editions=pair,**extra))
            timings.append(round(1000*(monotonic()-begin)))
        decode(value)
        ensure(set(opened)==(set(pair) if len(pair)==2 else set()) and
               {v["id"] for v in value["shelf"]}==scope and len(value["blocks"])<=6,"wrong_scope")
        stats["responses"] += 1
        ids = []
        for b in value["blocks"]:
            ensure(b["id"] not in ids and "待核释义" in b["text"] and
                   {p["edition"] for p in b["proofs"]}==set(pair),"invalid_comparison")
            ids.append(b["id"])
            seen.add(b["id"])
            for ed in pair:
                item = manifest[ed]["source"]
                proofs = [p for p in b["proofs"] if p["edition"]==ed]
                pages = dict(RevisionPage.objects.filter(document_revision_id=item["rev"],
                    page_number__in={p["page"] for p in proofs}).values_list("page_number","text"))
                for p in proofs:
                    ref = dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=p["page"])])
                    ensure(p["exact"] and p["url"]==page_link(ref) and
                           pages[p["page"]][p["start"]:p["end"]]==p["exact"],"wrong_proof")
                    stats["checked_segments"] += 1
        return value,ids

    contrast = ui.artifact(os.environ["TERM_CONTRAST"])
    ensure(contrast["code"]==[sha(ui),sha(rt),sha(echo)] and
           all(contrast[k]==basis[k] for k in ("source","knowledge","layout","manifest","vocabulary")),
           "different_pair_experiment")
    inventory,ids = get([])
    ensure(not ids and len(scope)==58 and all(r["pilot"] for r in inventory["shelf"]),"scope")
    tried = set()
    for flag,i,j in basis["samples"]:
        pair = [ordered[i],ordered[j]]
        if tuple(sorted(pair)) in tried:
            continue
        tried.add(tuple(sorted(pair)))
        first,ids = get(pair)
        ensure(ids,"no_matches")
        stats["pairs"] += 1
        if flag=="unread":
            ensure(not ui.artifact(receipt["books"][pair[1]])["summary"]["counts"]["second"]
                   and all(b["proofs"][0]["edition"]==pair[0] for b in first["blocks"]),"unread_target")
            stats["unread"] += 1
        if stats["pairs"]==1:
            ensure(not get(pair[:1])[1],"leaked_pair")
            ensure(get(pair[::-1])[1]==ids,"unstable")
            reject(reader,pair)
            reject(admin,pair+[next(iter(scope-set(pair)))])
            reject(admin,pair[:1]*2)
            reject(admin,["invalid"])
            reject(admin,pair,decision="save")
            ensure(not get(pair,query="不存在的查词"+checkpoint)[1],"filter")
            query = first["blocks"][0]["proofs"][0]["exact"][:12]
            ensure(ids[0] in get(pair,query=query)[1],"lost_source")
        if first.get("cursor") and not stats["paging"]:
            c = first["cursor"]
            cursor = [c["ordinal"],c["edition"],c["stamp"]]
            more = get(pair,cursor=cursor)[1]
            ensure(more and not set(ids).intersection(more),"duplicate_page")
            reject(admin,pair,cursor=cursor,query="改变")
            reject(admin,pair,cursor=cursor,focus="basis")
            reject(admin,pair,cursor=[c["ordinal"]+1,c["edition"],c["stamp"]])
            reject(admin,[pair[0],next(iter(scope-set(pair)))],cursor=cursor)
            stats["paging"] += 1
    for case in contrast["pairs"]:
        check()
        sample = case["samples"]
        pair = [ordered[case["left"]],ordered[case["right"]]]
        supplement,ids = get(pair,query="#补查")
        ensure((ids[0] if ids else None)==sample.get("echo") and
               all("补查" in b["kind"] for b in supplement["blocks"]), "different_echo")
        stats["echo_pairs"] += 1
        if ids and not stats["exact"]:
            block = supplement["blocks"][0]
            phrase = next(p["exact"] for p in block["proofs"] if "乙〔1〕重合处" in p["role"])
            for tag in ("#四字","#较长"):
                filtered,selected = get(pair,query="#补查 "+tag)
                expected = case["totals"]["length_4"]
                if tag=="#较长":
                    expected = case["totals"]["supplement"]-expected
                ensure(bool(selected)==bool(expected),"wrong_length_filter")
                for row in filtered["blocks"]:
                    ensure(("仅四字重合" in row["kind"])==(tag=="#四字"),"mixed_filter")
                    stats["filtered_cards"] += 1
            with patch.object(ui,"term_guide",side_effect=AssertionError("expanded_literal")):
                exact,raw_ids = get(pair,query="“"+phrase+"”")
            ensure(raw_ids and all("逐字相同" in b["kind"] and
                   all(phrase in "".join(p["exact"] for p in b["proofs"] if p["edition"]==ed)
                       for ed in pair) for b in exact["blocks"]),"wrong_literal")
            stats["exact"] += len(raw_ids)
    ensure(stats["unread"] and stats["paging"] and stats["exact"] and
           head==ui.compilation(ui.latest())[0],"missing_controls")
    timings.sort()
    report = dict(scope=checkpoint,comparison=digest(contrast),focus=focus,stats=dict(stats),unique=len(seen),cards=digest(sorted(seen)),
                  median_ms=timings[(len(timings)-1)//2],p95_ms=timings[(len(timings)*95-1)//100],
                  binary=sha256((bundle.parent/"MacOS/STLOperations").read_bytes()).hexdigest(),
                  program=sha256(Path(__file__).read_bytes()).hexdigest(),installed=False)
    print(digest(report),report,flush=True)
    return report


if __name__=="__main__":
    from books import verify_qualifier_desk as runner
    from contexts.session import safe
    with patch.object(runner,"exercise",exercise):
        safe(runner.main)

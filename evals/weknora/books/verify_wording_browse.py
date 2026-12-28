"""Check a bounded sample of on-demand original spellings through the actual Mac bundle."""
from pathlib import Path


def exercise(check, bundle, get, reject, admin, reader, opened, manifest, candidates, scope, checkpoint, stats):
    from catalog.services.academic_reading import ensure, digest
    from catalog.services.academic_wiki import page_link
    from catalog.models import RevisionPage
    from catalog.services.research import wording_inventory as wi
    ensure(all(Path(module.__file__).resolve().is_relative_to(bundle) for module in (wi, wi.bw)),
           "outside_package")
    tag = "#异页原话"
    seen_no_cue = seen_cue = False
    tested = set()
    for ed in sorted(scope):
        if ed not in candidates:
            continue
        check()
        source = manifest[ed]["source"]
        first = get([ed],query=tag)
        seen = set()
        def verify_page(value):
            nonlocal seen_no_cue, seen_cue
            for block in value["blocks"]:
                ensure("异页原话" in block["kind"] and block["id"] not in seen and block["origins"],
                       "wrong_wording_group")
                seen.add(block["id"])
                target = block["proofs"][0]
                proofs = {p["key"]:p for p in block["proofs"]}
                ensure(target["key"] == digest([block["id"],0,"同版另一页 · 待核原文"]),
                       "wrong_wording_target")
                numbers = {p["page"] for p in block["proofs"]}
                pages = dict(RevisionPage.objects.filter(document_revision_id=source["rev"],
                             page_number__in=numbers).values_list("page_number","text"))
                for p in block["proofs"]:
                    ref = dict(asset=source["asset"], rev=source["rev"], segments=[dict(page_number=p["page"])])
                    ensure(p["edition"] == ed and p["exact"] and p["url"] == page_link(ref)
                           and pages[p["page"]][p["start"]:p["end"]] == p["exact"], "wrong_wording_page")
                    stats["wording_segments"] += 1
                for origin in block["origins"]:
                    draft = opened[origin["id"]]
                    ensure(origin["statement"] == draft["unit"]["statement"], "wrong_wording_reading")
                    bases = [[digest([p["ref"]["id"],i,"出发稿 · 直接依据"])
                              for i in range(len(p["ref"]["segments"]))]
                             for p in draft["selected"] if p["role"]=="supports"]
                    for path in origin["paths"]:
                        rows = [proofs[k] for k in path["proofKeys"]]
                        left = [p for p in rows if p["role"] == "出发原话"]
                        right, = [p for p in rows if p["role"] == "另一处原话"]
                        ensure([p["key"] for p in rows if p["role"]=="出发稿 · 直接依据"] in bases
                               and left and all(p["page"] != target["page"] for p in left)
                               and right["page"] == target["page"]
                               and target["start"] <= right["start"] < right["end"] <= target["end"]
                               and "".join(p["exact"] for p in left) == right["exact"]
                               and right["exact"] in path["label"], "detached_wording")
                        cue = any(p["role"].endswith("措辞") for p in rows)
                        ensure(path["label"].rsplit(" · ",1)[-1].startswith("同分句有") == cue, "wrong_cue")
                        if cue:
                            seen_cue = True
                        else:
                            seen_no_cue = True
                        stats["wording_cued" if cue else "wording_plain"] += 1
                stats["wording_groups"] += 1
        verify_page(first)
        stats["wording_editions"] += 1
        if first["blocks"]:
            tested.add(ed)
        if first["cursor"] and len(tested)<=4:
            c = first["cursor"]
            cursor = [c["ordinal"], c["edition"], c["stamp"]]
            second = get([ed], query=tag, cursor=cursor)
            ensure(second["blocks"], "missing_wording_page")
            verify_page(second)
            reject(admin, [ed], query="", cursor=cursor)
            block = first["blocks"][0]
            query = tag+" "+block["proofs"][0]["exact"][:24].strip()
            ensure(block["id"] in {b["id"] for b in get([ed],query=query)["blocks"]}, "lost_wording")
            stats["wording_second_pages"] += 1
    ensure(seen_cue and seen_no_cue and len(tested)>=2, "insufficient_wording_variety")
    sample = sorted(tested)[:2]
    reject(reader, sample, query=tag)
    ensure(not get(sample, query=tag+" "+checkpoint)["blocks"], "ignored_wording_filter")
    stats["wording_nonempty"] = len(tested)

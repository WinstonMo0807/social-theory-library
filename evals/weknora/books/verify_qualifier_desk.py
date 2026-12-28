"""Reopen the actual Mac candidate through its authenticated handlers. No installed app changes."""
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
    from catalog.services.academic_reading import digest, ensure
    from catalog.services.research import chapter_qualifiers as cq, source_neighbours as nearby
    from catalog.services.academic_wiki import page_link
    from catalog.models import RevisionPage
    from d2_desk_decode import decode
    import research_desk as app
    import book_review_desk as ui

    ensure(bundle.name == "Resources" and bundle.parent.parent.suffix == ".app"
           and all(Path(m.__file__).resolve().is_relative_to(bundle) for m in
                   (app, ui, cq, cq.ct, cq.ct.look, cq.context, cq.roles, nearby)), "outside_package")
    with connection.cursor() as cur:
        cur.execute("show transaction_read_only")
        ensure(cur.fetchone()[0] == "on", "not_readonly")
    head, receipt = ui.compilation(ui.latest())
    result = ui.artifact(checkpoint)
    if focus in ("register","sequence_notes"):
        from catalog.services.research import reading_register as rr, scan_dependencies
        state = ui.last(ui.BASE/rr.STATUS)
        ensure(Path(rr.__file__).resolve().is_relative_to(bundle) and
               state["checkpoint"]==checkpoint and result["scope"]["layout"]==
               ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]
               and rr.available(state,result["scope"],ui.artifact)==result,"wrong_register")
        result = dict(result,**result["scope"])
    if focus=="source_arguments":
        from catalog.services.research import chapter_arguments as ca, reading_register as rr, scan_dependencies
        from catalog.services.research import argument_steps, argument_history
        ensure(Path(argument_history.__file__).resolve().is_relative_to(bundle),"outside_package")
        ensure(Path(argument_steps.__file__).resolve().is_relative_to(bundle),"outside_package")
        state = ui.last(ui.BASE/ca.STATUS)
        reg = ui.last(ui.BASE/rr.STATUS)
        index = rr.available(reg,result["scope"],ui.artifact)
        ensure(index and Path(ca.__file__).resolve().is_relative_to(bundle)
               and result["scope"]["layout"]==ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]
               and state["checkpoint"]==checkpoint
               and ca.available(state,result["scope"],reg["checkpoint"],ui.artifact)==result,"changed_analysis")
        result = dict(result,**result["scope"])
    ensure(head["checkpoint"] == result["source"] and ui.last(ui.BASE/ui.book_review.STATUS)["checkpoint"]
           == result["knowledge"], "changed_audit")
    if focus=="book_terms":
        from catalog.services.research import book_revisit as br,reading_attribution as ra,scan_dependencies
        modules = (ui,br,br.terms,br.argument_roles,ra)
        ensure(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules)
               and result["code"]==[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules]
               and result["layout"]==ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]
               and result["vocabulary"]==ui.term_guide()[2].fingerprint
               and result["publication"] is False and result["academic_acceptance"] is None,
               "changed_revisit")
        catalogue = result["targets"]
        ensure(result["cards"].keys()==result["paths"].keys()==catalogue.keys()
               and result["counts"]["targets"]==sum(map(len,catalogue.values())),"missing_targets")
        before = os.environ.get("REVISIT_BASELINE")
        if before:
            raw = ui.artifact(before)
            ensure(all(raw[k]==result[k] for k in ("source","knowledge","layout","manifest",
                       "vocabulary","active","visible","eligible","cards")),"changed_ungrouped_paths")
        ensure(catalogue.keys()==receipt["books"].keys(),"incomplete_shelf")
        candidates = set(result["eligible"])
    elif focus in ("interruptions","followups"):
        from catalog.services.research import chapter_followups as cf,reading_interruptions as gaps,scan_dependencies
        modules = (ui,cf,gaps,cf.echoes,cf.cq)
        ensure(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules)
               and result["program"]==[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules]
               and ui.last(ui.BASE/gaps.STATUS)["checkpoint"]==result["audit"]
               and ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]==result["layout"]
               and result["publication"] is False and result["academic_acceptance"] is None,"wrong_desk")
        catalogue = result["tables"][focus]
        candidates = set(catalogue)
    elif focus=="attribution":
        from catalog.services.research import reading_attribution as ra, reading_sections as sections, scan_dependencies
        modules = (ra,ui,sections,sections.section)
        ensure(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules)
               and result["section_version"]==sections.VERSION
               and result["code"][1:]==[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules]
               and result["version"]==ra.VERSION and result["rules"]==ra.rr.rules()
               and ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]==result["layout"]
               and not result["publication"] and result["academic_acceptance"] is None,"changed_cases")
        catalogue = result["cards"]
        candidates = set(catalogue)
    elif focus=="source_arguments":
        catalogue = {ed:[digest(row) for row in rows] for ed,rows in result["books"].items()}
        candidates = set(catalogue)
    elif focus=="sequence_notes":
        from catalog.services.research import reading_passages
        ensure(Path(reading_passages.__file__).resolve().is_relative_to(bundle),"external_passages")
        catalogue = result["index"]
        ensure(catalogue.keys()==receipt["books"].keys(),"wrong_sequence_scope")
        candidates = {ed for ed,v in result["books"].items() if v.get("已二读",0)}
        all_units = set()
    elif focus=="register":
        catalogue = result["cases"]
        candidates = {ed for ed,v in result["books"].items() if v.get("初读",0)}
        ensure(set(catalogue)==receipt["books"].keys(),"wrong_register_scope")
    elif focus=="pending":
        import repeat_desk
        ensure(Path(repeat_desk.__file__).resolve().is_relative_to(bundle)
               and result["desk"] == sha256(Path(repeat_desk.__file__).read_bytes()).hexdigest()
               and result["academic_acceptance"] is None,"changed_hold_program")
        catalogue = result["by_edition"]
        candidates = set(catalogue)
    elif focus == "gaps":
        from catalog.services.research import reading_gaps
        ensure(Path(reading_gaps.__file__).resolve().is_relative_to(bundle)
               and result["desk"]==sha256(Path(reading_gaps.__file__).read_bytes()).hexdigest()
               and result["publication"] is False and result["academic_acceptance"] is None,"changed_gaps")
        catalogue = result["gap_cards"]
        candidates = set(catalogue)
    elif focus == "scope_check":
        from catalog.services.research import scope_evidence as se,reading_alternatives as alt,scan_dependencies
        modules = (ui,se,se.ar,se.argument_roles,se.marks,se.marks.origin,alt,ui.reading_gaps)
        ensure(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules)
               and result["program"]==[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules]
               and result["layout"]==ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]
               and result["publication"] is False and result["academic_acceptance"] is None, "changed_rule")
        catalogue = {ed:[r["id"] for r in rows] for ed,rows in result["books"].items()}
        candidates = set(catalogue)
        snapshots = {ed:ui.artifact(receipt["books"][ed])["entry"]["snapshot"] for ed in catalogue}
    elif focus == "sentence_uses":
        from catalog.services.research import sentence_uses as su, reading_alternatives as alt, scan_dependencies
        import voice_scope_desk as voices
        modules = (ui,voices,su,alt)
        ensure(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in modules)
               and result["program"]==[sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules]
               and result["tables"]==[voices.CATALOG,voices.CONTINUED]
               and ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]==result["layout"]
               and result["publication"] is False and result["academic_acceptance"] is None, "changed_uses")
        catalogue = {ed:[r["id"] for r in rows] for ed,rows in result["books"].items()}
        candidates = set(catalogue)
    elif focus == "basis":
        from catalog.services.research import reading_alternatives as alt, scan_dependencies
        ensure(Path(alt.__file__).resolve().is_relative_to(bundle)
               and result["program"][1]==sha256(Path(alt.__file__).read_bytes()).hexdigest()
               and result["publication"] is False and result["academic_acceptance"] is None
               and ui.last(ui.BASE/scan_dependencies.STATUS)["checkpoint"]==result["layout"],"wrong_comparison")
        catalogue = {ed:[f["id"] for f in v["groups"]] for ed,v in result["by_edition"].items()}
        candidates = set(catalogue)
    elif focus == "scan":
        from catalog.services.research import scan_excerpts as sx
        import scan_followup
        ensure(all(Path(m.__file__).resolve().is_relative_to(bundle) for m in (sx,scan_followup))
               and result["program"][1] == sha256(Path(sx.__file__).read_bytes()).hexdigest()
               and result["version"] == sx.VERSION and not result["published"] and not result["approved"]
               and ui.last(ui.BASE/sx.STATUS)["checkpoint"]==checkpoint, "changed_excerpts")
        catalogue = ui.artifact(result["layout"])["by_edition"]
        candidates = set(catalogue)
    else:
        ensure(result["program"][1] == sha256(Path(cq.__file__).read_bytes()).hexdigest()
               and result["neighbour_rule"] == sha256(Path(nearby.__file__).read_bytes()).hexdigest()
               and result["version"] == cq.VERSION and result["publication"] is False, "changed_rule")
        catalogue = result["sections"]
        candidates = set(catalogue)
    actors = get_user_model().objects.filter(is_active=True)
    admin = actors.get(username="stl-test-admin")
    reader = actors.get(username="stl-test-reader")
    stats, timings, per_book = Counter(), [], {}
    scope = receipt["books"].keys()
    req = dict(op="researchDesk",discourse=True,view="sequence",section="continuous",mode="book_review",
               focus=focus,query="")
    metric, check_text = {"qualifiers":("cards","未判定学术关系"),"neighbours":("windows","均由机器提出"),
                          "register":("初读","未核定发言者"),
                          "sequence_notes":("已二读","邻句不自动充当证据"),
                          "source_arguments":("windows","两次结果来自同一模型"),
                          "attribution":("attribution","先核直接依据和发言者"),
                          "gaps":("gap_cards","原文待查"),
                          "interruptions":("interruptions","没有完整二读结果"),
                          "followups":("followups","不自动认定学术关系"),
                          "book_terms":("targets","不据此认定两段论证相关"),
                          "scope_check":("groups","范围原话只说明字句的位置"),
                          "sentence_uses":("groups","稿数不增加独立来源"),
                          "basis":("groups","多份释义不能增加独立来源"),
                          "pending":("cards","机器暂缓提议与待查说明"),
                          "scan":("sentences","两次识别比较的是整块")}[focus]

    def reject(user, selected, **extras):
        check()
        try:
            app.serve(user,dict(req, editions=selected, **extras))
        except (ValueError,PermissionError) as exc:
            ensure(str(exc) != "held", "held")
            stats["denied"] += 1
            return
        raise ValueError("request_not_refused")

    opened = {}
    def get(selected, **extras):
        check()
        original = ui.authorized_volume
        def limited(item, *args):
            ensure(item["edition"] in selected, "outside_selection")
            return original(item,*args)
        opened.clear()
        original_reopen = ui.reopen
        def capture(*args,**kwargs):
            view = original_reopen(*args,**kwargs)
            if focus in ("book_terms","sequence_notes","source_arguments","sentence_uses","scope_check"):
                opened.update(view.entries)
            return view
        with patch.object(ui, "authorized_volume", side_effect=limited),patch.object(ui,"reopen",new=capture):
            begin = monotonic()
            value = app.serve(admin,dict(req,editions=selected,**extras))
            timings.append(round((monotonic()-begin)*1000))
        decode(value)
        size = len(json.dumps(value,ensure_ascii=False).encode())
        ensure(size<8_000_000,"oversize_message")
        stats["largest_body"] = max(stats["largest_body"],size)
        ensure({v["id"] for v in value["shelf"]} == scope and len(value["blocks"]) <= 6,
               "different_catalog")
        stats["responses"] += 1
        return value

    def collect(selected, **opts):
        keys, cursor = [], None
        uncited = focus=="scope_check" and opts.get("query","").partition(" ")[0]==ui.reading_gaps.WORDING_QUERY
        marker = "未进入引据不等于漏掉有效条件" if uncited else check_text
        audit_rows = focus=="sequence_notes" and len(selected)==1 and not opts
        if audit_rows:
            ed = selected[0]
            register = ui.artifact(catalogue[ed]["register"])
            pending = [row for row in register["rows"] if "已二读" in row[6]]
            ordinal = ui.artifact(receipt["books"][ed])["ordinal"]
            offset = 0
            used = set()
        while True:
            check()
            value = get(selected, **opts, **({"cursor":cursor} if cursor else {}))
            for b in value["blocks"]:
                ensure(marker in b["kind" if focus=="gaps" else "text"] and b["proofs"]
                       and b["id"] not in keys, "false_status_or_duplicate")
                keys.append(b["id"])
                ed, = {p["edition"] for p in b["proofs"]}
                ensure(ed in selected, "outside_scope")
                item = manifest[ed]["source"]
                numbers = {p["page"] for p in b["proofs"]}
                if audit_rows:
                    # Independently consume the registered ranges, in order, once per sentence.
                    targets = [p for p in b["proofs"] if p["role"].startswith("原句 ")]
                    begin = offset
                    members = {}
                    while targets:
                        row = pending[offset]
                        offset += 1
                        ensure(row[0]==pending[begin][0] and row[2]==pending[begin][2]
                               and row[1]==pending[begin][1]+offset-begin-1,"crossed_gap")
                        for page,a,z in row[4]:
                            p = targets.pop(0)
                            ensure([page,a,z]==[p["page"],p["start"],p["end"]]
                                   and p["role"].startswith(f"原句 {row[1]+1} · "+row[5]), "different_line")
                        stats.update(sentences=1,uncited=int(not row[7]),cross_page=int(len(row[4])>1))
                        for uid,_,_,_ in row[7]:
                            if uid in opened:
                                members[uid] = opened[uid]["unit"]
                    ensure(1<=offset-begin<=8, "unbounded_material")
                    for j,(uid,u) in enumerate(members.items(),1):
                        ensure(f'{j} · {u["question"]}\n{u["statement"]}' in b["text"],"lost_interpretation")
                        for piece in opened[uid]["selected"]:
                            for s in piece["ref"]["segments"]:
                                ensure(any((p["page"],p["start"],p["end"])==
                                           (s["page_number"],s["start"],s["end"]) and "所选原文" in p["role"]
                                           for p in b["proofs"]),"lost_support")
                    used.update(members)
                    ensure(b["text"].count("发言者待核 · 机器建议为")==len(members),"extra_note")
                    if "无检索文字的 PDF 页" in b["text"]:
                        stats.update(gap_cards=1)
                if focus=="source_arguments":
                    row, = [r for r in result["books"][ed] if digest(r)==b["id"]]
                    register = ui.artifact(index["index"][ed]["register"])
                    source = {x[3]:x for x in register["rows"]}
                    actual = [(v["page"],v["start"],v["end"]) for v in b["proofs"] if v["role"].startswith("原句 ")]
                    wanted = []
                    for j,mid in enumerate(row["originals"],row["first"]):
                        line = source[mid]
                        ensure(line[:2]==[row["run"],j] and "已二读" in line[6],"skipped_sentence")
                        wanted.extend(map(tuple,line[4]))
                    ensure(actual==wanted and set(row["origins"])<=opened.keys(),"wrong_originals")
                    for prior in row["origins"]:
                        ensure(opened[prior]["unit"]["statement"] in b["text"],"missing_prior")
                        for piece in opened[prior]["selected"]:
                            for s in piece["ref"]["segments"]:
                                ensure(any((p["page"],p["start"],p["end"])==
                                           (s["page_number"],s["start"],s["end"]) and "所选原文" in p["role"]
                                           for p in b["proofs"]),"missing_basis")
                    center = source[row["originals"][row["anchor"]]]
                    ensure(any(p["role"].endswith("中心句") and [p["page"],p["start"],p["end"]] in center[4]
                               for p in b["proofs"]),"changed_center")
                    for v,chain in enumerate(row.get("steps",[])):
                        first,*detail = [ui.artifact(h,s)["reply"] for h,s in chain]
                        ensure(first["问题"] in b["text"] and first["释义"] in b["text"],"missing_main")
                        expected = {i for i in range(len(row["originals"])) if i!=row["anchor"]}
                        details = {k:val for packet in detail for k,val in packet.items()}
                        ensure(len(row["decisions"][v])==len(expected)
                               and len(details)==sum(len(p) for p in detail)
                               and len(first["逐句"])==len(expected),"lost_steps")
                        for i,role,second,state in row["decisions"][v]:
                            expected.remove(i)
                            name = str(81-i if v else 11+i)
                            cue = ("复读" if v else "初次")+role
                            ensure(first["逐句"][name]==role and any(
                                p["role"].startswith(f'原句 {row["first"]+i+1} · ') and cue in p["role"]
                                for p in b["proofs"]),"lost_screen")
                            if second is not None:
                                m = details.pop(name)
                                ensure(m["作用"]==second and m["原意"] in b["text"] and m["理由"] in b["text"]
                                       and (state=="机器提议" or
                                            f"{role} → {second} · {state}，暂缓连线" in b["text"]),
                                       "lost_reassessment")
                        ensure(not details and not expected,"unaccounted_sentences")
                        if len(selected)==1 and not opts:
                            stats.update(decisions=len(first["逐句"]),calls=len(chain))
                    for h,s in row.get("answers",[]):
                        raw = ui.artifact(h,s)["reply"]
                        ensure(raw["问题"] in b["text"] and raw["释义"] in b["text"]
                               and all(l["理由"] in b["text"] and l["原意"] in b["text"]
                                       for l in raw["联系"]),"missing_interpretation")
                    if len(selected)==1 and not opts:
                        stats.update(sentences=len(row["originals"]),answers=2,
                                     repeated=sum(len(v["links"])==2 for v in row["links"]))
                if uncited:
                    saved, = [v for v in result["overlooked"][ed] if v["id"]==b["id"]]
                    ensure(saved["keys"]==[p["key"] for p in b["proofs"]],"wrong_cue")
                elif focus=="scope_check":
                    tag,_,word = opts.get("query","").partition(" ")
                    label = se.TAGS.get(tag,"all")
                    if tag not in se.TAGS:
                        word = opts.get("query","")
                    if not word:
                        matches = {}
                        for row in result["books"][ed]:
                            members = [(uid,status) for uid,_,status,tags in row["members"]
                                       if label=="all" or label in tags]
                            if members:
                                matches[digest([se.VERSION,snapshots[ed],row["source"],
                                                [u for u,_ in members]])] = (members,row)
                        members,row = matches[b["id"]]
                        ensure(b["text"].count("发言者待核 · 机器建议为")==len(members), "extra_members")
                        for j,(uid,status) in enumerate(members,1):
                            u = opened[uid]["unit"]
                            ensure(f'稿 {j} · {se.LABEL[status]}' in b["text"] and
                                   f'{j} · {u["question"]}\n{u["statement"]}' in b["text"],"lost_scope")
                        if not opts:
                            ensure(all(any(p["key"]==digest([ref,0,p["role"]]) for p in b["proofs"])
                                       for ref in row["proofs"]), "scope_without_origin")
                            if len(selected)==1:
                                stats.update(drafts=len(members))
                if focus=="sentence_uses":
                    group, = [r for r in result["books"][ed] if r["id"]==b["id"]]
                    ensure(group["parent"] in group["proofs"] and
                           b["text"].count("发言者待核 · 机器建议为")==len(group["members"]), "missing_actor")
                    for j,u in enumerate(group["members"],1):
                        entry = opened[u]
                        unit = entry["unit"]
                        ensure(f'{j} · {unit["question"]}\n{unit["statement"]}' in b["text"]
                               and any(p["parent"]["id"]==group["parent"] for p in entry["selected"]),
                               "different_claim")
                    proof_keys = []
                    for ref in group["proofs"]:
                        labels = {p["role"] for p in b["proofs"] if p["key"]==digest([ref,0,p["role"]])}
                        ensure(len(labels)==1, "missing_evidence")
                        label, = labels
                        proof_keys.extend(digest([ref,i,label]) for i in range(
                            sum(1 for p in b["proofs"] if p["role"]==label)))
                    ensure(proof_keys==[p["key"] for p in b["proofs"]], "different_evidence")
                if focus=="attribution":
                    expected = result["panels"][b["id"]]
                    actual = [p["key"] for p in b["proofs"] if p["role"].startswith("篇章〔")]
                    ensure(expected==actual and (not actual or "不能确认本句归属" in b["text"]),
                           "missing_section_evidence")
                    if len(selected)==1 and not opts:
                        stats.update(section_anchors=len(actual), with_section=int(bool(actual)))
                if focus=="book_terms":
                    departure = {p["page"] for p in b["proofs"] if p["role"]=="出发稿 · 直接依据"}
                    arrival = {p["page"] for p in b["proofs"] if p["role"]=="同版另一页 · 待核原文"}
                    ensure(departure and arrival and not departure & arrival,"same_page")
                    origins = b["origins"]
                    expected = result["paths"][ed][b["id"]]
                    actual = {o["id"]:[p["id"] for p in o["paths"]] for o in origins}
                    ensure(len(actual)==len(origins) and actual and all(v and set(v)<=set(expected[k])
                           for k,v in actual.items()),"foreign_path")
                    if not opts:
                        ensure(actual==expected,"lost_origins")
                        if len(selected)==1:
                            stats.update(paths=sum(map(len,actual.values())),readings=len(actual))
                    proofs = {p["key"]:p for p in b["proofs"]}
                    ensure(b["proofs"][0]["key"]==digest([b["id"],0,"同版另一页 · 待核原文"]),
                           "substituted_target")
                    for o in origins:
                        entry = opened[o["id"]]
                        u = entry["unit"]
                        ensure(o["statement"]==u["statement"] and o["question"]==u["question"]
                               and o["scope"]==(u["scope"].strip() or "未写明"),"misattributed_reading")
                        bases = [[digest([p["ref"]["id"],i,"出发稿 · 直接依据"])
                                  for i in range(len(p["ref"]["segments"]))]
                                 for p in entry["selected"] if p["role"]=="supports"]
                        for path in o["paths"]:
                            items = [proofs[k] for k in path["proofKeys"]]
                            ensure([p["key"] for p in items if p["role"]=="出发稿 · 直接依据"] in bases
                                   and {"出发词语","另一处词语","依据所在原句"}<={p["role"] for p in items}
                                   and any(p["role"].endswith("措辞") for p in items),"detached_reading")
                pages = dict(RevisionPage.objects.filter(document_revision_id=item["rev"],
                    page_number__in=numbers).values_list("page_number","text"))
                for p in b["proofs"]:
                    ref = dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=p["page"])])
                    ensure(p["url"] == page_link(ref) and p["exact"] and
                           pages[p["page"]][p["start"]:p["end"]] == p["exact"], "wrong_origin")
                    stats["checked_segments"] += 1
            c = value["cursor"]
            if not c:
                if audit_rows:
                    ensure(offset==len(pending) and used==opened.keys() and not (used & all_units),
                           "incomplete_sequence")
                    all_units.update(used)
                    if ordinal in (2,35,46,4):
                        print("pilot",ordinal,offset,len(used),len(keys),flush=True)
                return keys
            cursor = [c["ordinal"], c["edition"], c["stamp"]]
            ensure(value["blocks"] and len(keys) <= result["counts"][metric], "cursor_loop")
            if not stats["pages"]:
                reject(admin, selected, cursor=cursor, query="变更")
                reject(admin, selected, cursor=cursor, focus="scope")
                reject(admin, selected, cursor=[c["ordinal"]+1,c["edition"],c["stamp"]])
            stats["pages"] += 1

    manifest = ui.read("discourse-1/chapter-catalog.json", ui.MANIFEST)["editions"]
    inventory = get([])
    ensure(not inventory["blocks"] and len(scope)==58 and
           {v["id"] for v in inventory["shelf"] if v["pilot"]} == candidates, "wrong_scope")
    for ed in sorted(scope):
        check()
        if focus=="register":
            page = get([ed])
            ensure(len(page["blocks"])==min(6,result["books"][ed]["初读"]),"wrong_first_page")
            stats.update(initial_samples=len(page["blocks"]))
            req["query"] = "#归属"
        keys = collect([ed])
        if focus=="register":
            req["query"] = ""
        if focus=="sequence_notes":
            per_book[ed] = keys
            stats.update(editions=1,unique_cards=len(keys))
            continue
        groups = catalogue.get(ed,{})
        ordered_ids = focus in ("pending","basis","gaps","interruptions","followups","register","attribution",
                                "book_terms","source_arguments","sentence_uses","scope_check")
        if ordered_ids:
            ensure(keys==catalogue.get(ed,[]),"wrong_card_order")
        expected = len(groups) if focus=="scan" or ordered_ids else sum(r["counts"][metric] for r in groups.values())
        ensure(len(keys) == expected, "wrong_count")
        per_book[ed] = keys
        stats.update(editions=1,unique_cards=len(keys))
        if groups:
            print("chapters",len(groups),"cards",len(keys),flush=True)
    if focus=="book_terms":
        ensure(stats["readings"]==result["counts"]["readings"]
               and stats["paths"]==result["counts"]["cards"],"lost_readings")
        from books import verify_wording_browse
        verify_wording_browse.exercise(check, bundle, get, reject, admin, reader, opened, manifest, candidates,
                                       scope, checkpoint, stats)
    pair = sorted([ed for ed in per_book if per_book[ed]],key=lambda ed:-len(per_book[ed]))[:2]
    ensure(pair,"no_cards")
    if len(pair)==1:
        pair.append(next(ed for ed in per_book if ed not in pair))
    if focus=="source_arguments":
        ensure(stats["sentences"]==result["counts"]["sentences"]
               and result["counts"]["links"]==sum(len(r["links"]) for rows in result["books"].values() for r in rows)
               and stats["repeated"]==result["counts"].get("repeated",None if result["counts"]["links"] else 0),
               "lost_argument")
        if "decisions" in result["counts"]:
            ensure(stats["decisions"]==result["counts"]["decisions"] and stats["calls"]==result["counts"]["calls"],
                   "lost_steps")
        if result["version"]==argument_steps.VERSION and ui.artifact(result["plan"]).get("control"):
            previous = ui.artifact(ui.artifact(result["plan"])["control"])
            for ed,keys in per_book.items():
                if not keys:
                    continue
                n = str(ui.artifact(receipt["books"][ed])["ordinal"])
                row, = result["books"][ed]
                expected_old = set()
                block, = get([ed])["blocks"]
                voices = {}
                full = Counter()
                challenge = {}
                for v,packets in enumerate(row["steps"]):
                    initial = ui.artifact(*packets[0])["reply"]["逐句"]
                    for label, name in initial.items():
                        if name in ("反证", "修正"):
                            pos = int(label)-11 if not v else 81-int(label)
                            challenge.setdefault(pos, set()).add(name)
                    for h,s in packets[1:]:
                        for name,detail in ui.artifact(h,s)["reply"].items():
                            pos = int(name)-11 if not v else 81-int(name)
                            voices.setdefault(pos,set()).add(detail["发言"])
                            if detail["作用"] in ("反证", "修正"):
                                challenge.setdefault(pos,set()).add(detail["作用"])
                            if len(detail["理由"])==80:
                                full[pos] += 1
                if ed in previous["books"]:
                    prior, = previous["books"][ed]
                    current = {(l["index"],l["predicate"]) for l in row["links"] if len(l["links"])==2}
                    expected_old = {(l["index"],l["predicate"]) for l in prior["links"] if len(l["links"])==2}-current
                    for v,(h,s) in enumerate(prior["answers"]):
                        raw = ui.artifact(h,s)["reply"]
                        for link in raw["联系"]:
                            pos = int(link["句"])-11 if not v else 81-int(link["句"])
                            voices.setdefault(pos,set()).add(link["发言"])
                            if link["作用"] in ("反证", "修正"):
                                challenge.setdefault(pos,set()).add(link["作用"])
                        ensure(raw["问题"] in block["text"] and all(
                            item["理由"] in block["text"] and item["原意"] in block["text"] for item in raw["联系"]),
                            "lost_old_explanation")
                    stats["prior_only"] += len(expected_old)
                varying = {i for i,values in voices.items() if len(values)>1}
                ensure(("【反证与修正】" in block["text"]) == bool(challenge), "missing_challenge")
                stats.update(challenge_positions=len(challenge),
                             both_readings=sum(len(v)==2 for v in challenge.values()))
                for i in range(len(row["originals"])):
                    roles = [p["role"] for p in block["proofs"]
                             if p["role"].startswith(f'原句 {row["first"]+i+1} · ')]
                    expected = "与".join(name for name in ("反证","修正") if name in challenge.get(i, ()))
                    ensure(all((expected+"待辨" in role if expected else "待辨" not in role)
                               for role in roles), "wrong_challenge_position")
                    ensure(roles and all(("理由写满" in role)==(i in full) and
                                         ("发言待核" in role)==(i in varying) for role in roles),
                           "wrong_review_mark")
                stats.update(full_reasons=sum(full.values()),full_positions=len(full),voice_review=len(varying))
                predicates = {"#理由待核":bool(full),"#发言待核":bool(varying),
                              "#反证与修正":bool(challenge),
                              "#改判":any(k=="作用有分歧" for part in row["decisions"] for _,_,_,k in part),
                              "#旧线索":bool(expected_old),
                              "#曾截断":previous["holds"].get(n,[None,None])[1]=="incomplete"}
                for word,visible in predicates.items():
                    ensure(collect([ed],query=word)==(keys if visible else []),"different_history_filter")
                    stats["history_filters"] += 1
                if expected_old:
                    needle = get([ed])["blocks"][0]["proofs"][0]["exact"][:12]
                    ensure(collect([ed],query="#旧线索 "+needle)==keys,"lost_history_query")
            with patch.object(argument_history,"comparison",side_effect=ValueError("different_argument_history")):
                reject(admin,pair)
        with patch.object(ca,"available",return_value=None):
            stale = get(pair)
            ensure(not stale["blocks"] and not any(s["pilot"] for s in stale["shelf"]),"obsolete_result")
    if focus=="register":
        req["query"] = "#归属"
    if focus=="scope_check":
        ensure(stats["drafts"]==result["counts"]["drafts"],"partial_drafts")
        other = ui.reading_gaps.WORDING_QUERY
        expected = result["overlooked"]
        for ed in sorted(scope):
            wanted = expected.get(ed,[])
            found = collect([ed],query=other)
            ensure(found==[r["id"] for r in wanted],"missed_uncited")
            stats.update(phrase_views=1,phrase_cards=len(found))
        ensure(stats["phrase_cards"]==result["coverage"]["cards"],"lost_cues")
        if stats["phrase_cards"]:
            ed = next(ed for ed,v in expected.items() if v)
            page = get([ed],query=other)
            sample = page["blocks"][0]["proofs"][0]["exact"].strip()
            ensure(sample and page["blocks"][0]["id"] in collect([ed],query=other+" "+sample[:8]),
                   "wrong_cue_query")
            ensure(not collect([ed],query=other+" "+checkpoint),"ignored_cue_term")
            reject(reader,[ed],query=other)
            combo = sorted([ed,next(other_ed for other_ed in pair if other_ed!=ed)])
            ensure(collect(combo,query=other)==[r["id"] for n in combo for r in expected.get(n,[])],
                   "different_cue_pair")
        for tag,flag in se.TAGS.items():
            ed = max(pair,key=lambda e:sum(flag in m[-1] for g in result["books"].get(e,[]) for m in g["members"]))
            wanted = []
            for group in result["books"].get(ed,[]):
                members = [m[0] for m in group["members"] if flag=="all" or flag in m[-1]]
                if members:
                    wanted.append(digest([se.VERSION,snapshots[ed],group["source"],members]))
            ensure(collect([ed],query=tag)==wanted,"bad_scope_filter")
            stats.update(filters=1)
    if focus=="sentence_uses":
        for tag,flag in su.TAGS.items():
            ed = max(pair,key=lambda e:sum(flag in g["flags"] for g in result["books"].get(e,[])))
            wanted = [g["id"] for g in result["books"].get(ed,[]) if flag in g["flags"]]
            ensure(collect([ed],query=tag)==wanted,"different_marker")
            stats.update(filters=1)
    ensure(collect(pair) == [k for ed in sorted(pair) for k in per_book[ed]], "different_pair")
    ensure(not collect(pair,query="不存在的核查标记-"+checkpoint), "ignored_query")
    item = get(pair)["blocks"][0]
    prefix = "#归属 " if focus=="register" else ""
    if focus=="sentence_uses":
        label = item["text"].split("完整原句〔",1)[1].split("〕",1)[0]
        term = next(p["exact"].strip()[:16] for p in item["proofs"] if
                    p["role"].startswith("〔"+label+"〕") and p["exact"].strip())
    else:
        term = item["proofs"][0]["exact"][:16]
    if focus=="scope_check":
        # A phrase can select only some of the siblings. Membership changes the card identity.
        needle = item["proofs"][0]["exact"].strip()[:16]
        ensure(needle and any(needle in p["exact"] for b in get(pair,query=needle)["blocks"]
                              for p in b["proofs"]), "lost_phrase")
    else:
        ensure(item["id"] in collect(pair,query=prefix+term), "lost_query")
    if focus=="register":
        for n in (2,35,46,4):
            ed, = [e for e in scope if ui.artifact(receipt["books"][e])["ordinal"]==n]
            query = "#仅初读"
            warm = get([ed],query=query)
            saved = timings[-1]
            with patch.object(rr,"available",return_value=None):
                direct = get([ed],query=query)
            ensure(warm["blocks"]==direct["blocks"] and warm["cursor"]==direct["cursor"],"cold_difference")
            stats.update(controls=1,warm_ms=saved,full_ms=timings[-1])
    reject(reader,pair)
    reject(admin, pair+[next(ed for ed in scope if ed not in pair)])
    reject(admin,[pair[0],pair[0]])
    reject(admin,["invalid"])
    reject(admin,pair,focus="unsupported")
    ensure(ui.compilation(ui.latest())[0] == head, "moved")
    check()
    timings.sort()
    if focus=="sequence_notes":
        ensure(stats["sentences"]==result["counts"]["已二读"]
               and stats["uncited"]==stats["sentences"]-result["counts"]["有引据"],
               "lost_unquoted_material")
        stats.update(visible_units=len(all_units))
    if focus=="attribution":
        ensure(stats["with_section"]==len(result["sections"])
               and stats["section_anchors"]==sum(map(len,result["panels"].values())), "missing_sections")
    report = dict(scope=checkpoint,focus=focus,stats=dict(stats),median_ms=timings[(len(timings)-1)//2],
                  p95_ms=timings[(len(timings)*95-1)//100], cards=digest(per_book),
                  binary=sha256((bundle.parent/"MacOS/STLOperations").read_bytes()).hexdigest(),
                  program=sha256(Path(__file__).read_bytes()).hexdigest(),installed=False)
    if focus=="book_terms":
        report["baseline"] = before
    print(digest(report),report,flush=True)
    return report


def main():
    from contexts.session import Probe,TrialGuard
    from d2_work import BASE,desk
    import sys,tempfile
    bundle = Path(os.environ["QUALIFIER_PACKAGE"]).resolve()
    folder = Path(tempfile.mkdtemp(prefix="qualifiers-check-",dir=BASE))
    print(folder.name,flush=True)
    desk.verify_directory(folder)
    os.environ["ST"] = str(bundle)
    sys.path.insert(0,str(bundle))
    probe = Probe()
    with TrialGuard(folder,"chapter-qualifiers",read=probe.read) as guard:
        guard.check()
        report = exercise(guard.check, os.environ["QUALIFIER_AUDIT"], bundle, os.environ["QUALIFIER_FOCUS"])
        guard.check()
        with (folder/"metrics.json").open("x") as output:
            json.dump(report,output,sort_keys=True)


if __name__=="__main__":
    from contexts.session import safe
    safe(main)

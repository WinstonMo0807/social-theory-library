"""Read-only whole-book review in the existing Mac chapter picker."""
from catalog.models import Work
from catalog.services.academic_reading import authorized_volume, digest, ensure
from catalog.services.academic_wiki import page_link
from catalog.services.research import book_compilation as bc, book_review, compilation_receipts, reading_gaps
from catalog.services.retrieval import report_book as paging
from blind_review import BASE, last, read, verify_directory
from chapter_catalog import MANIFEST, allowed, current_operator
from context_desk import artifact
from continuous_desk import pieces
from ordered_desk import compilation, latest


def reopen(item, statuses, row, idx, visible, check, packets=None, *, nominate=False):
    book = authorized_volume(item, statuses, check)
    entry = row["entry"]
    ensure(row["edition"]==item["edition"] and row["queue"]==idx["queue"]
           and row["legacy"]==idx["legacy"] and row["ordinal"]==idx["ordinal"]
           and entry["snapshot"]==book.snapshot==idx["snapshot"], "different_edition")
    if not entry["bindings"]:
        ensure(not row["summary"]["counts"]["drafts"], "missing_reading")
        return book_review.EditionReview(book, [], visible, check)
    queue = artifact(row["queue"])
    ledger = artifact(entry["ledger"])
    fetch = compilation_receipts.bound(artifact, ledger, entry)
    records,_,summary = bc.replay(book, book.plan(check,780), artifact(queue["atlas"]), queue,
                                artifact(row["legacy"]), ledger, entry, fetch, check)
    ensure(summary==row["summary"], "changed_reading")
    if nominate:
        from catalog.services.research import reading_attribution as support
        visible = support.eligible(visible,support.assess(book,row,records,artifact,check))
    if packets is not None:
        packets.extend(records)
    return book_review.EditionReview(book, records, visible, check)


def register_page(item,statuses,part,idx,visible,check,report,query):
    """Missing or stale materialization falls back to an authorized, read-only replay."""
    from catalog.services.research import reading_register as rr
    if report is None:
        records = []
        view = reopen(item,statuses,part,idx,visible,check,records)
        value = rr.collect(view.book,view.book.plan(check,780),part,records,artifact,check)
    else:
        ed = item["edition"]
        point = report["index"][ed]
        book = authorized_volume(item,statuses,check)
        ensure(point["part"]==digest(part) and part["queue"]==idx["queue"]
               and part["ordinal"]==idx["ordinal"] and part["legacy"]==idx["legacy"]
               and part["edition"]==ed and book.snapshot==idx["snapshot"]==part["entry"]["snapshot"]
               and book.source["access"]==item["access"],"changed_register")
        value = artifact(point["register"])
        ensure(dict(rr.summary(value))==report["books"][ed],"wrong_register_counts")
        view = book_review.EditionReview(book,[],visible,check)
    return view,rr.cards(view.book,part,value,query,check)


def term_guide():
    from hashlib import sha256
    from pathlib import Path
    from catalog.services.academic_links import MentionIndex, vocabulary
    from catalog.services.retrieval import scholarly_context as ctx
    from context_desk import MANIFEST as context_manifest

    guide = artifact(context_manifest)
    ensure(guide["protocol"]==ctx.PROTOCOL and guide["complete"] and guide["stage"]=="navigation_only"
           and sha256(Path(ctx.__file__).read_bytes()).hexdigest()==guide["code"],"wrong_guide")
    words = MentionIndex(vocabulary({r["work"] for r in guide["books"].values()}))
    ensure(words.fingerprint==guide["lexicon"],"changed_terms")
    return context_manifest,guide,words


def open_terms(view, records, guide, index, works, check, *, disputed=()):
    from catalog.services.research import reading_terms
    src = view.book.source
    pointer = guide["books"][src["edition"]]
    ensure((pointer["stamp"],pointer["revision"],pointer["work"],pointer["asset"])==
           (src["revision"],src["rev"],src["work"],src["asset"]), "wrong_edition")
    part = artifact(pointer["key"],pointer["body"])
    return reading_terms.Edition(view,records,part,index,works,check,disputed=disputed)


def comparisons(selected, books, statuses, receipt, snapshot, visible, check, guide, index, titles,
                query, stamp, cursor, limit, policy):
    from catalog.services.research import reading_terms
    start,skip = paging.resume(cursor,stamp,selected)
    ensure(start==0 and (cursor is None or len(selected)==2),"invalid_pair_cursor")
    if len(selected)!=2:
        return [],None
    views,blocks = [],[]
    works = {books[ed]["work"] for ed in selected}
    for ed in selected:
        check()
        records = []
        view = reopen(books[ed],statuses,artifact(receipt["books"][ed]),
                      snapshot[1]["index"][ed],visible,check,records,nominate=True)
        disputed = reading_terms.disputed_for(policy,ed,records)
        views.append(reading_terms.Quoted(view,records,disputed=disputed,check=check) if guide is None else
                     open_terms(view,records,guide,index,works,check,disputed=disputed))
    following = None
    render = reading_terms.card
    if guide is None:
        rows = reading_terms.quoted_matches(*views,reading_terms.quotation(query),check)
    elif query.partition(" ")[0]=="#补查":
        from catalog.services.research import reading_echoes
        tag,phrase = reading_echoes.filters(query.partition(" ")[2].strip())
        matches = reading_echoes.compare(*views,phrase,check)
        rows = ((bundle,) for bundle in reading_echoes.bundles(reading_echoes.selected(matches,tag),check))
        render = reading_echoes.joint_card
    else:
        rows = reading_terms.matches(*views,query,check)
    for i,match in enumerate(rows):
        if i<skip:
            continue
        if len(blocks)==limit:
            return blocks,following
        card = render(*match,titles)
        proofs = [piece for book,ref,label in card.pop("evidence") for piece in pieces(book,ref,label)]
        ensure({p["edition"] for p in proofs}==set(selected) and
               len({p["key"] for p in proofs})==len(proofs), "wrong_comparison")
        blocks.append(dict(card,proofs=proofs))
        following = paging.cursor(stamp,selected[0],i)
    return blocks,None


def pack_revisit(book,card,proofs):
    """Return each attributed passage once. Paths point only into this card."""
    distinct = {p["key"]:p for p in proofs}
    for origin in card["origins"]:
        for path in origin["paths"]:
            keys = {}
            for ref,label in path.pop("evidence"):
                for p in pieces(book,ref,label):
                    ensure(distinct.setdefault(p["key"],p)==p,"conflicting_evidence")
                    keys[p["key"]] = None
            path["proofKeys"] = list(keys)
    return list(distinct.values())


# Read-only compatibility with the enrolled fifth study. No private job or worker is started.
READING_START = "e72e2006c705661035d2123fbd85f7fbbb73e99f9077eacadf89808a2a715982"
READING_DRIVER = "276e153186a97e8d8ff513d6d230c252af9a8277ba23c7c907fa8db1df24178e"
PASS_AUDIT = "57aec42b59f193b4f223e8dabf229159653ed164b606b375fff662319f400cc5"


def interruption_receipt(gaps, source, knowledge, layout):
    """A finished round already has a verified audit, even before a separate desk attachment."""
    scope = dict(source=source, knowledge=knowledge, layout=layout)
    explicit = last(BASE/gaps.STATUS)
    if layout and explicit.get("state") == gaps.VERSION and scope.items() <= explicit.items():
        return explicit
    pointer = last(BASE/f"reading-loop-{READING_START}.jsonl")
    if not pointer or not layout:
        return {}
    journal = artifact(pointer["checkpoint"])
    state = journal["state"]
    if (journal["start"] != READING_START or journal["program"] != READING_DRIVER
            or journal["publication"] is not False or journal["academic_acceptance"] is not None
            or state["stage"] != "ready" or type(state["rounds"]) is not int or state["rounds"] < 29):
        return {}
    plan = artifact(state["plan"])
    if (not scope.items() <= plan.items() or plan["priority"] != "continuous" or plan["resume"]
            or plan["published"] is not False or plan["academic_acceptance"] is not None
            or plan["counts"]["books"] != 58):
        return {}
    audit = artifact(plan["audit"])
    ensure(audit["program"] == PASS_AUDIT, "different_audit")
    wanted = gaps.inventory(audit, **scope)
    from collections import Counter
    manual = Counter((n, root) for n, rows in wanted.items()
                     for root, _, _, _, kind in rows if kind == "manual")
    ensure(plan["manual"] == [[n, root, count] for (n, root), count in sorted(manual.items())],
           "changed_manual_count")
    return dict(scope, state=gaps.VERSION, checkpoint=plan["audit"], round=pointer["checkpoint"])


def subscription_gaps(user, request, check, limit):
    """Use the normal subscription, independent of the experimental 58-edition library."""
    from catalog.services.research import subscription_review as subscriptions

    actor = current_operator(user)
    selected = sorted(request["editions"])
    query = request.get("query", "").strip()
    available = subscriptions.shelf(actor)
    ensure(set(selected) <= available.keys(), "unavailable_subscription")
    shelf = [dict(id=ed, title=item["title"], pilot=True, info="订阅任务 · 单句补读未完成",
                  url=page_link(dict(asset=item["asset"], rev=item["rev"],
                                     segments=[dict(page_number=1)])))
             for ed, item in available.items()]
    stamp = digest(["subscription-gaps-1", str(actor.pk), query, [(ed, available[ed]) for ed in selected]])
    start, skip = paging.resume(request.get("cursor"), stamp, selected)
    blocks, cursor, more = [], None, False
    for n, ed in enumerate(selected):
        if n < start:
            continue
        item = available[ed]
        book, cards = subscriptions.reopen(actor, ed, item, check)
        for i, card in enumerate(cards):
            check()
            if n == start and i < skip:
                continue
            proofs = [piece for ref, label in card["evidence"] for piece in pieces(book, ref, label)]
            if query and query not in card["kind"] and not any(
                    query in "".join(book.verify(ref)) for ref, _ in card["evidence"]):
                continue
            if len(blocks) == limit:
                more = True
                break
            blocks.append(dict(id=card["id"], title=item["title"], kind=card["kind"],
                               text=card["text"], proofs=proofs))
            cursor = paging.cursor(stamp, ed, i)
        if more:
            break
    check(True)
    ensure(subscriptions.shelf(current_operator(user)) == available, "changed_subscriptions")
    msg = ("当前可读的订阅任务中没有单句补读失败记录。" if not shelf else
           "选择一版或两版，核对未完成的单句及前后文。" if not selected else
           f"本批 {len(blocks)} 处。请按页核对。待核句未计入完成量，邻句只供理解。")
    return dict(shelf=sorted(shelf, key=lambda r:(r["title"], r["id"])),
                hits=[], blocks=blocks, cursor=cursor if more else None, stamp=stamp, message=msg)


def open_review(user, request, check, limit):
    if request.get("focus") == "subscription_gaps":
        return subscription_gaps(user, request, check, limit)
    selected = sorted(request["editions"])
    focus = request.get("focus","all")
    query = request.get("query","").strip()
    ensure(type(focus) is str and (focus in book_review.FOCUS or focus in
                                  ("markers","gaps","scan","columns","repeats","pending","qualifiers","neighbours",
                                   "basis","terms","book_terms","followups","interruptions","register","attribution",
                                   "sequence_notes","source_arguments","sentence_uses","scope_check","held_sources")),
           "unknown_filter")
    verify_directory(BASE)
    verify_directory(BASE/"discourse-1")
    manifest = read("discourse-1/chapter-catalog.json",MANIFEST)["editions"]
    statuses, books = allowed(current_operator(user),manifest,selected)
    snapshot = latest()
    branch = compilation(snapshot) if snapshot else None
    head = last(BASE/book_review.STATUS)
    ensure(snapshot and branch and head, "no_current_knowledge")
    source, receipt = branch
    report = artifact(head["checkpoint"])
    visible = book_review.active(source,head,report)
    layout_view = focus in ("basis","scope_check","sentence_uses","terms","book_terms","followups",
                            "sequence_notes","source_arguments","held_sources")
    if layout_view:
        from catalog.services.research import reading_alternatives as alternatives, scan_dependencies, scan_queue
        basis_head = last(BASE/scan_dependencies.STATUS)
        ensure(basis_head,"missing_layout")
        policy = artifact(basis_head["checkpoint"])
        cleared = alternatives.usable(report,basis_head,policy,scan_dependencies.VERSION,scan_queue.INDEX)
        if focus=="held_sources":
            # Reopen original active inputs solely for the private hold explanation.
            from catalog.services.research import held_readings
        else:
            visible = cleared
    titles = {str(pk):title for pk,title in Work.objects.filter(
        pk__in=[item["work"] for item in books.values()]).values_list("pk","title")}
    if focus=="interruptions":
        from catalog.services.research import reading_interruptions as gaps, scan_dependencies
        def interrupted():
            layout = last(BASE/scan_dependencies.STATUS)
            receipt_head = interruption_receipt(gaps, source["checkpoint"], head["checkpoint"],
                                                layout.get("checkpoint"))
            return receipt_head, layout
        state_head,layout = interrupted()
        available = (state_head.get("state")==gaps.VERSION and
                     (state_head.get("source"),state_head.get("knowledge"),state_head.get("layout"))==
                     (source["checkpoint"],head["checkpoint"],layout.get("checkpoint")))
        missing = gaps.inventory(artifact(state_head["checkpoint"]),source["checkpoint"],head["checkpoint"],
                                 layout["checkpoint"]) if available else {}
    if focus in ("register","sequence_notes","source_arguments"):
        from catalog.services.research import reading_register as rr, scan_dependencies
        def register_state():
            return last(BASE/rr.STATUS),last(BASE/scan_dependencies.STATUS)
        register,layout = register_state()
        ensure(layout.get("source")==source["checkpoint"] and layout.get("knowledge")==head["checkpoint"],
               "stale_layout")
        scope = dict(source=source["checkpoint"],knowledge=head["checkpoint"],layout=layout["checkpoint"])
        register_report = rr.available(register,scope,artifact)
        if focus=="source_arguments":
            from catalog.services.research import chapter_arguments as ca, argument_history
            arg_head = last(BASE/ca.STATUS)
            trials = ca.available(arg_head,scope,register["checkpoint"],artifact) if register_report else None
            ensure(layout==basis_head,"changed_layout")
        else:
            rr.filters(query)
    chapter_view = focus in ("qualifiers","neighbours","followups")
    if chapter_view:
        from catalog.services.research import chapter_qualifiers as cq, source_neighbours as nearby
        from catalog.services.academic_links import MentionIndex, vocabulary
        lexicon = MentionIndex(vocabulary(set()))
    shelf = []
    for ed,item in books.items():
        check()
        row = artifact(receipt["books"][ed])
        ensure(row["edition"]==ed, "wrong_edition")
        counts = row["summary"]["counts"]
        header = f'二读 {counts["second"]} 句 · 形成 {counts["drafts"]} 份机器稿'
        active = counts["second"] if focus in ("gaps","scan","basis") else counts["drafts"]
        if focus=="scope_check":
            active = counts["second"]
            header = f'二读 {active} 句 · {counts["drafts"]} 份工作稿，可独立查未引措辞'
        if focus=="source_arguments":
            active = len(trials["books"].get(ed,())) if trials else 0
            header = f"可查 {active} 组两次核读的原文" if active else "当前进度没有完整的两次核读"
            if trials and str(row["ordinal"]) in trials["holds"]:
                header = "判读未通过检查，已暂缓"
        if focus=="sequence_notes":
            active = counts["second"]
            header = f'可连读 {active} 句 · 含未作引据的原文' if active else "暂无二读原文，可查初读与引据"
        if focus=="register":
            active = counts["first"]
            header = f'初读 {active} 句 · 其中二读 {counts["second"]} 句'
            if register_report:
                header += f' · 归属待核 {register_report["books"][ed].get("归属",0)} 句'
        if focus=="interruptions":
            parts = missing.get(row["ordinal"],())
            active = sum(b-a for _,_,a,b,_ in parts)
            manual = sum(kind=="manual" for *_,kind in parts)
            header = f"截断后未读 {active} 句 · 待人工核读 {manual} 句" if available else "本轮缺口尚未核对"
        if focus=="basis" and active:
            header = f'二读 {counts["second"]} 句 · 可查同一依据，暂不计待核图文'
        if focus=="terms":
            active = True
            header = "可查原文，已有二读稿" if counts["drafts"] else "可查原文，暂无二读稿"
        if focus=="book_terms":
            header = f'从 {active} 份二读稿中查找直接依据' if active else "暂无二读稿，仍可查原文"
        if focus=="repeats":
            active = counts.get("holds",0)
            header = f"暂缓提议 {active} 项（含其他原因）"
        if focus=="pending":
            active = counts.get("holds",0) + counts.get("notes",0)
            header = f'暂缓 {counts.get("holds",0)} 项 · 待查说明 {counts.get("notes",0)} 处'
        if chapter_view:
            groups = cq.candidates(row["summary"])
            active = len(groups)
            header = f"{active} 个已初读且有工作稿的连续章组" if active else "暂无可核对的连续章组"
        if focus=="held_sources":
            active = bool(counts["drafts"])
            header = f'已有 {counts["drafts"]} 份机稿，可查版面暂缓原因' if active else "暂无二读稿"
        if focus=="columns":
            header = "可查扫描页的栏序和坐标"
            active = True
        shelf.append(dict(id=ed, title=titles[item["work"]], info=header, pilot=bool(active),
                          url=page_link(dict(asset=item["asset"],rev=item["rev"],segments=[dict(page_number=1)]))))
    stamp = digest([book_review.VERSION, reading_gaps.VERSION, str(user.pk), source["checkpoint"], head["checkpoint"],
                    focus, query, [books[e] for e in selected]])
    if focus=="held_sources":
        stamp = digest([stamp,held_readings.VERSION])
    if focus in ("attribution","terms","book_terms","followups","sequence_notes","source_arguments"):
        from catalog.services.research import reading_attribution as support
        stamp = digest([stamp,support.VERSION,support.rr.VERSION])
    if focus=="attribution":
        from catalog.services.research import reading_sections as sections
        stamp = digest([stamp,sections.VERSION])
    if focus in ("register","sequence_notes","source_arguments"):
        stamp = digest([stamp,rr.rules(),register,layout])
    if focus=="source_arguments":
        stamp = digest([stamp,ca.VERSION,argument_history.VERSION,arg_head])
    if focus=="sequence_notes":
        from catalog.services.research import reading_passages as passages
        ensure(layout==basis_head,"changed_layout")
        stamp = digest([stamp,passages.VERSION])
    if focus=="interruptions":
        stamp = digest([stamp,gaps.VERSION,state_head,layout])
    if focus=="followups":
        from catalog.services.research import chapter_followups as follow
        stamp = digest([stamp,follow.VERSION,follow.echoes.VERSION])
    if layout_view:
        stamp = digest([stamp,alternatives.VERSION,basis_head])
    if focus=="scope_check":
        from catalog.services.research import scope_evidence as limits, pending_context
        stamp = digest([stamp,limits.VERSION,limits.ar.VERSION,reading_gaps.WORDING,pending_context.VERSION])
    if focus=="sentence_uses":
        import voice_scope_desk as voices
        from catalog.services.research import sentence_uses
        voice_index, forms, works = voices.load()
        continued = voices.continuation_index(voice_index)
        stamp = digest([stamp,sentence_uses.VERSION,voices.CATALOG,voices.CONTINUED,forms.lexicon])
    if focus=="book_terms":
        from catalog.services.research import book_revisit
        context_id,guide,words = term_guide()
        stamp = digest([stamp,book_revisit.VERSION,book_revisit.GROUPING,
                        book_revisit.terms.VERSION,context_id,words.fingerprint])
    if focus=="terms":
        from catalog.services.research import reading_terms
        if reading_terms.quotation(query) is not None:
            guide = words = None
            stamp = digest([stamp,reading_terms.VERSION,"quoted"])
        else:
            context_id, guide, words = term_guide()
            from catalog.services.research import reading_echoes
            stamp = digest([stamp,reading_terms.VERSION,reading_echoes.VERSION,context_id,words.fingerprint])
    if chapter_view:
        stamp = digest([stamp, cq.VERSION, nearby.VERSION, lexicon.fingerprint])
    if focus in ("repeats","pending"):
        import repeat_desk
        stamp = digest([stamp,repeat_desk.VERSION,repeat_desk.repair.VERSION])
        pending_disputes = None
        if focus == "pending":
            from catalog.services.research import scan_dependencies, scan_queue, reading_alternatives
            pending_head = last(BASE/scan_dependencies.STATUS)
            if (pending_head and pending_head.get("source") == source["checkpoint"]
                    and pending_head.get("knowledge") == head["checkpoint"]):
                layout = artifact(pending_head["checkpoint"])
                reading_alternatives.usable(report, pending_head, layout, scan_dependencies.VERSION,
                                            scan_queue.INDEX)
                pending_disputes = frozenset(layout["contexts"])
            stamp = digest([stamp,repeat_desk.pending_context.VERSION,pending_head])
    if focus in ("scan","columns"):
        from catalog.services.research import scan_queue
        import scan_followup
        stamp = digest([stamp,scan_queue.VERSION,scan_queue.INDEX,scan_queue.VISION,scan_followup.VERSION])
    if focus=="scan":
        from catalog.services.research import scan_excerpts, scan_dependencies
        def state():
            return last(BASE/scan_excerpts.STATUS), last(BASE/scan_dependencies.STATUS)
        scan_heads = state()
        excerpts = scan_followup.results(*scan_heads,source["checkpoint"],head["checkpoint"],artifact)
        stamp = digest([stamp,scan_heads,scan_excerpts.VERSION])
    if focus=="markers":
        import marker_review
        marker_head,extra = marker_review.state(source,head,receipt)
        _,forms,_ = marker_review.voices.load()
        stamp = digest([stamp,marker_head,forms.lexicon,marker_review.comparison.VERSION,marker_review.layout.VERSION])
    start, skip = paging.resume(request.get("cursor"),stamp,selected)
    blocks = []
    cursor = None
    more = False
    if focus=="terms":
        blocks,cursor = comparisons(selected,books,statuses,receipt,snapshot,visible,check,
                                    guide,words,titles,query,stamp,request.get("cursor"),limit,policy)
        more = bool(cursor)
        start = len(selected)
    for n, ed in enumerate(selected[start:],start):
        check()
        item = books[ed]
        packets = []
        part = artifact(receipt["books"][ed])
        idx = snapshot[1]["index"][ed]
        if focus=="source_arguments" and (not trials or ed not in trials["books"]):
            continue
        if focus=="register":
            review,cards = register_page(item,statuses,part,idx,visible,check,register_report,query)
        else:
            review = reopen(item,statuses,part,idx,visible,check,packets,
                            nominate=focus in ("followups","book_terms","sequence_notes","source_arguments"))
        if chapter_view:
            chapters = cq.dossiers(review, packets, artifact(receipt["books"][ed]), artifact, lexicon, check)
            display = cq.cards if focus == "qualifiers" else nearby.cards
            if focus=="followups":
                cards = (card for chapter in chapters for card in follow.cards(review,
                         follow.build(review.book,chapter,check,disputed=policy["cases"]),query,check))
            else:
                cards = (card for chapter in chapters for card in display(review, chapter, query, check))
        elif focus=="book_terms":
            disputed = book_revisit.terms.disputed_for(policy,ed,packets)
            edition = open_terms(review,packets,guide,words,{item["work"]},check,disputed=disputed)
            revisit = book_revisit.Revisit(edition,packets,disputed,check)
            cards = revisit.cards(query,check,skip=skip if n==start else 0,take=limit-len(blocks)+1)
        elif focus in ("sequence_notes","source_arguments"):
            if register_report:
                point = register_report["index"][ed]
                ensure(point["part"]==digest(part),"changed_register")
                index = artifact(point["register"])
            else:
                index = rr.collect(review.book,review.book.plan(check,780),part,packets,artifact,check)
            if focus=="source_arguments":
                cards = argument_history.cards(review,part,index,packets,policy["contexts"],trials,artifact,query,check)
            else:
                atlas = artifact(artifact(part["queue"])["atlas"])
                cards = passages.cards(review,part,index,atlas,policy["contexts"],query,check)
        elif focus=="attribution":
            findings = support.assess(review.book,part,packets,artifact,check)
            cards = sections.cards(review,findings,sections.analyze(review,check),query,check)
        elif focus=="interruptions":
            part = artifact(receipt["books"][ed])
            cards = gaps.cards(review.book,part,missing.get(part["ordinal"],()),artifact,query,check)
        elif focus in ("repeats","pending"):
            cards = repeat_desk.cards(review,packets,artifact(receipt["books"][ed]),query,check,
                                      include_pending=focus=="pending",disputed=pending_disputes)
        elif focus=="scope_check":
            tag,_,phrase = query.partition(" ")
            if tag==pending_context.QUERY:
                findings = pending_context.cards(review,packets,phrase.strip(),policy["contexts"],check)
                cards = reading_gaps.caution(findings,packets)
            elif tag==reading_gaps.WORDING_QUERY:
                cards = reading_gaps.unselected(review,packets,phrase.strip(),policy["contexts"],check)
            else:
                scope_review = limits.project(review,packets,check)
                cards = reading_gaps.caution(limits.cards(review,scope_review,query,check),packets)
        elif focus=="sentence_uses":
            atlas, table = voices.sources(review.book,manifest,voice_index,forms)
            _, _, pairs, _, _ = voices.continued_source(review.book,manifest,continued,forms,check)
            rows = sentence_uses.groups(review,atlas,table,pairs,forms,check)
            cards = reading_gaps.caution(sentence_uses.cards(review,rows,query,check),packets)
        elif focus=="basis":
            cards = reading_gaps.caution(alternatives.cards(review,query,check),packets)
        elif focus=="columns":
            pages = scan_queue.current(review.book,artifact,check)
            cards = scan_queue.early_page_alerts(review.book,pages,query,check)
        elif focus=="held_sources":
            used = {s["page_id"] for r in packets for ref in r["context"] for s in ref["segments"]}
            pages = scan_queue.current(review.book,artifact,check,referenced=used)
            cards = held_readings.cards(review,packets,policy,pages,query,check)
        elif focus=="scan":
            cases,pages = scan_queue.evidence(review,packets,artifact,check)
            witnesses = scan_queue.observations(pages,artifact) if excerpts is None else {}
            cards = scan_followup.annotated(review,packets,cases,pages,query,witnesses,check,excerpts=excerpts)
        elif focus=="gaps":
            cards = reading_gaps.cards(review,packets,query,check)
        elif focus=="markers":
            cards = reading_gaps.caution(marker_review.cards(review,packets,extra,forms,query,check),packets)
        elif focus!="register":
            cards = reading_gaps.caution(review.cards(focus,query,check),packets)
        offset = skip if n==start and focus=="book_terms" else 0
        for i,card in enumerate(cards,offset):
            if n==start and i<skip:
                continue
            if len(blocks)==limit:
                more = True
                break
            proofs = [piece for ref,label in card.pop("evidence") for piece in pieces(review.book,ref,label)]
            if focus=="book_terms":
                proofs = pack_revisit(review.book,card,proofs)
            ensure(proofs and len({p["key"] for p in proofs})==len(proofs), "changed_proofs")
            blocks.append(dict(card, title=titles[item["work"]], proofs=proofs))
            cursor = paging.cursor(stamp,ed,i)
        del review
        if more:
            break
    ensure(last(BASE/book_review.STATUS)==head and latest()==snapshot and compilation(snapshot)==branch,
           "changed_reading")
    ensure(allowed(current_operator(user),manifest,selected)==(statuses,books), "changed_scope")
    check(True)
    if focus=="scan":
        ensure(state()==scan_heads,"changed_image_checks")
    if focus=="source_arguments":
        ensure(last(BASE/ca.STATUS)==arg_head and register_state()==(register,basis_head),"changed_arguments")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        msg += ("逐句比较论断、依据和限定。可用 #改判、#旧线索、#曾截断 筛选分步对照。机器判读均待核。"
                if trials else "尚无对应当前修订和版面审核结果的成对判读。")
    elif focus=="sequence_notes":
        ensure(register_state()==(register,basis_head),"changed_register")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        msg += "每组至多八句。标题、缺页或二读中断处分开。图文有疑点的释义和仅引标题的释义暂缓。"
    elif focus=="register":
        ensure(register_state()==(register,layout),"changed_register")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 句。")
        msg += "只查已初读的原句。按原话或 #论点、#限定、#引语、#归属、#目录、#题文、#未归章 筛选。可空格组合。"
        if not register_report:
            msg += "最新清单尚未生成，按所选版本现场核读。"
    elif focus=="attribution":
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 份待核稿。")
        msg += "可按篇题、疑似署名或原句查找。分开核对本篇撰者与句中发言者。只有标题作直接依据的稿件暂缓自动提名。"
    elif focus=="markers":
        ensure(last(marker_review.LOG)==marker_head,"changed_markers")
        info = "部分段落有模型抽查。" if extra else "当前仅查原文规则，暂无同版次进度的完整模型抽查。"
        if extra and extra["origin"]["source"]!=source["checkpoint"]:
            info = "未变化的旧段逐处核回模型摘录，新增段仅查原文规则。"
        msg = info + ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。") + "同句或重合仅供核页，发言归属和适用范围待查。"
    elif focus=="book_terms":
        ensure(last(BASE/scan_dependencies.STATUS)==basis_head and
               words.fingerprint==term_guide()[2].fingerprint, "changed_inputs")
        msg = ("选择有二读稿的版本。" if not selected else f"本批 {len(blocks)} 组。")
        msg += "按版分别追读。每处原文只列一次，展开拟问可核对各稿的直接依据。词义和发言者需另核。"
        if selected and not blocks:
            msg += "当前条件下未找到线索，可另查全文。"
    elif focus=="terms":
        ensure(last(BASE/scan_dependencies.STATUS)==basis_head and
               (words is None or words.fingerprint==term_guide()[2].fingerprint), "changed_inputs")
        if len(selected)<2:
            msg = "请选择两个版本。至少一版要有可用的二读工作稿，另一本可直接查正文。"
        else:
            msg = (f"本批 {len(blocks)} 处。甲是出发稿，乙是待核原文。" if blocks else
                   "指定两版在当前筛选下没有可用对读。可放宽原词或改查全文。")
            msg += "两版已标记的图文疑点均暂缓对读，仍可查阅原文。"
        if query.partition(" ")[0]=="#补查":
            msg += "相同的乙书原句每组至多四条。可输入 #补查 #较长 或 #补查 #四字 分开核对。"
        else:
            msg += ("仅逐字查找引号内的原话。" if guide is None else
                    "默认查词表写法。输入 #补查 查看词表外线索，加引号逐字查原话。")
        msg += "待核图文、异常语境和只有标题作直接依据的稿件暂不提名。"
    elif focus=="interruptions":
        ensure(interrupted()==(state_head,layout),"changed_gaps")
        msg = ("本轮缺口尚未核对，请等逐句核查完成。" if not available else
               "选择一版或两版查看截断处。保留未读状态，单句重试仍截断的材料需人工核读。" if not selected else
               f"上次核查的截断区间 · 本批 {len(blocks)} 处，保留相邻句供核页。")
    elif focus=="followups":
        ensure(lexicon.fingerprint==MentionIndex(vocabulary(set())).fingerprint and
               last(BASE/scan_dependencies.STATUS)==basis_head,"changed_inputs")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        msg += "从引据原词追到同章另一处，再看紧接的限定或推论。待核图文和只有标题作直接依据的稿件不参与，原词相同不保证所指相同。"
    elif focus=="scope_check":
        ensure(last(BASE/scan_dependencies.STATUS)==basis_head,"layout_changed")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        if query.partition(" ")[0]==pending_context.QUERY:
            msg += "释义与邻句有连续相同的字句，含至少六个文字或数字，本段未检出。请核对原依据。暂缓图文另查。"
        elif query.partition(" ")[0]==reading_gaps.WORDING_QUERY:
            msg += "逐句查看没有一份稿完整选中的措辞，含未出稿原文。未判定其作用和归属。暂缓图文另查。"
        else:
            msg += "逐稿对照范围和引据。选“未引措辞”可查没有出稿的原句。暂缓图文另查。"
    elif focus=="sentence_uses":
        ensure(last(BASE/scan_dependencies.STATUS)==basis_head and
               voices.MentionIndex(voices.vocabulary(works)).fingerprint==forms.lexicon,"inputs_changed")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 句。")
        msg += "逐版列出多稿共用或有发言、跨句引号线索的原句。暂缓图文另查。角色和立场均待核。"
    elif focus=="basis":
        ensure(last(BASE/scan_dependencies.STATUS)==basis_head,"layout_changed")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        msg += "各版分别比对。所有直接依据相同才列在一起。依赖待核图文的释义暂不计入，请查“引据核图”。"
    elif chapter_view:
        ensure(lexicon.fingerprint == MentionIndex(vocabulary(set())).fingerprint, "changed_terms")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        msg += ("按版分别核对连续章组。仅查机器选段未完整带出的措辞，原词复现或转折不证明存在反证。"
                if focus == "qualifiers" else "按依据所在原句分组，分别保留释义和选段。相邻句供核对，未自动列为证据。")
    elif focus in ("repeats","pending"):
        if focus=="pending":
            ensure(last(BASE/scan_dependencies.STATUS)==pending_head,"changed_layout")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        msg += ("可查“缺依据”或“一处多用”。相邻语境供核页，同文不等于支持。编号重复不增加证据。"
                if focus=="pending" else "仅列同一栏内重复的编号。其他原因请查“暂缓与待查”。")
    elif focus=="held_sources":
        ensure(last(BASE/scan_dependencies.STATUS)==basis_head,"layout_changed")
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 份机稿。")
        msg += "先看每处选段为何暂缓，再核原页。输入语境可能影响释义。原文仍可查阅。"
    elif focus in ("scan","columns"):
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。")
        msg += ("点页码核原图。直接选用和仅作语境逐句分列，同一释义可涉及多句，数量不累加。"
                if focus=="scan" else "按 PDF 物理页排查，未二读的页面也可查看。横向间隔可能来自多栏、表格或其他排版。")
    elif focus=="gaps":
        msg = ("选择一版或两版。" if not selected else f"本批 {len(blocks)} 组。") + "未选用和异常可重叠。异常是初读提示，须回原页核实。"
    else:
        msg = ("选择一版或两版。按原文分句核对共引，按同一段落查看范围和补读提示。" if not selected else
               f'{book_review.FOCUS[focus]} · 本批 {len(blocks)} 组。编号对应下方原文，发言者与证据作用均待核。')
    return dict(shelf=sorted(shelf,key=lambda r:(not r["pilot"],r["title"],r["id"])),
                hits=[], blocks=blocks, cursor=cursor if more else None, stamp=stamp, message=msg)

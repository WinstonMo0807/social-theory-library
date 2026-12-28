"""Audit current quotations against verified file bytes. Reuse immutable page decisions only."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from books import physical_uses as uses, verify_physical as physical, knowledge
from contexts.session import protected, safe
from d2_discourse_plan import BASE, desk, key, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited

ORIGINAL_USES = "80898c8fe985236215f655422b172e70b765a33918ed7d09c0634d60b3aedaef"


def identity(book, ref, j, snap, files, rule):
    seg = ref["segments"][j]
    page = book.pages[seg["page_number"]-1]
    valid(seg["page_id"] == page.key == str(snap.pk) and snap.page_number == page.number
          and str(snap.document_revision_id) == ref["rev"] and snap.text == page.text
          and snap.content_hash == page.checksum and page.checksum == sha256(snap.text.encode()).hexdigest(),
          "wrong_page")
    return key([rule, files, ref, j, snap.text_source, snap.blocks, snap.geometry])


def legacy(raw, hints, margins, book, ref, j, snap):
    """Adopt only a checked locator, including its geometry, never a prior permission or approval."""
    mid = ref["id"]
    row = raw["results"][mid][j]
    saved = raw["pages"][str(snap.pk)]
    valid(row["asset"] == ref["asset"] and row["revision"] == ref["rev"]
          and saved["physical"] == snap.page_number and saved["source"] == book.source["edition"]
          and row["ref"] == mid and row["snapshot"] == book.snapshot, "changed_layer")
    if row["state"] != "exact":
        row = hints["results"][mid][str(j)]
        if row["state"] == "text":
            row = margins["results"][mid][str(j)]
        valid(row["geometry"] == key(snap.geometry) and row["block_digest"] == key(snap.blocks)
              and row["source"] == snap.text_source, "changed_coordinates")
    return row


def validate(book, ref, j, row):
    src = ref["segments"][j]
    valid(row["ref"] == ref["id"] and row["part"] == j and row["page_id"] == src["page_id"]
          and row["snapshot"] == book.snapshot and row["page"] == src["page_number"]
          and row["semantic_acceptance"] is None and row["visual_confirmation"] is False, "wrong_position")
    if row["state"] == "block_hint":
        valid(row["blocks"] and row["source"] == "ocr" and not row["character_positions"], "misleading_box")
        return "scan"
    if row["state"] in ("exact","exact_after_margins"):
        valid(row["boxes"] and all(0 <= a < c <= 1 and 0 <= b < d <= 1 for a,b,c,d in row["boxes"])
              and row["end"]-row["start"] == src["end"]-src["start"], "wrong_span")
        return "layer"
    return "pending"


def resolve(book, ref, j, snap, page, layer):
    from catalog.services.research import physical_quotation, revision_boxes
    row = physical_quotation.locate(book, ref, j, layer)
    if row["state"] != "exact":
        row = revision_boxes.margin_layer(book, ref, j, snap, page, layer)
    if validate(book, ref, j, row) == "layer":
        valid(layer.text[row["start"]:row["end"]] == book.verify(ref)[j], "different_quote")
    return row


def original(asset, lookup, off, check):
    """Trace metadata only. A superseded reader asset can never supply text or a file."""
    valid(asset.kind=="normalized" and asset.is_current and asset.status=="ready"
          and str(asset.pk) not in off and asset.sha256 and asset.byte_size>0 and asset.page_count>0,
          "invalid_reader")
    seen, route = set(), []
    row = asset
    while True:
        check()
        valid(row.pk not in seen and row.status=="ready" and row.edition_id==asset.edition_id
              and row.sha256==asset.sha256 and row.page_count==asset.page_count
              and row.access_status==asset.access_status and row.byte_size==asset.byte_size,
              "different_ancestor")
        seen.add(row.pk)
        route.append([str(row.pk),row.kind,row.version])
        if row.kind=="original":
            valid(row.is_current and str(row.pk) not in off and row.source_asset_id is None,
                  "inactive_original")
            return row,key(route),len(route)-2
        valid(row.kind=="normalized" and row.source_asset_id and row.source_asset_id not in seen,
              "invalid_parent")
        parent = lookup(row.source_asset_id)
        valid(parent is not None and parent.pk==row.source_asset_id and
              (parent.kind!="normalized" or (not parent.is_current and parent.version<row.version)),
              "wrong_ancestor")
        row = parent


def lineage(item, off, check):
    from catalog.models import Asset
    ed = item["edition"]
    valid(not {ed,item["asset"],item["rev"]} & off, "withdrawn")
    records = Asset.objects.filter(edition_id=ed)
    # Look up intermediate nodes by foreign key only; never follow a sibling by file name/hash.
    def lookup(pk):
        return records.only("id","edition_id","kind","source_asset_id","is_current","status",
                            "version","access_status","sha256","page_count","byte_size").filter(pk=pk).first()
    asset = records.get(pk=item["asset"],kind=Asset.Kind.NORMALIZED)
    parent,stamp,depth = original(asset,lookup,off,check)
    valid(str(asset.pk)==item["asset"] and str(asset.edition_id)==ed
          and asset.access_status==item["access"], "wrong_reader")
    return asset,parent,stamp,depth


def run(check, store, args):
    import fitz
    import ordered_desk as ui
    from catalog.models import RevisionPage
    from catalog.services.research import book_review as review, physical_quotation, revision_boxes
    from catalog.services.research import scan_dependencies, book_compilation
    from books import layout_impact
    watch, budget = limited(store, check)
    items, access, _, _, preview, edits, off, fresh = sources(watch)
    source, receipt = ui.compilation(ui.latest())
    head = desk.last(BASE/review.STATUS)
    visible = review.active(source, head, ui.artifact(head["checkpoint"]))
    status = desk.last(BASE/scan_dependencies.STATUS)
    layout = ui.artifact(status["checkpoint"])
    valid(len(items) == 58 and receipt["origin"]["edits"] == key(edits)
          and receipt["origin"]["preview"] == preview and layout["source"] == source["checkpoint"]
          and layout["knowledge"] == head["checkpoint"] and layout["code"] == layout_impact.programs()
          and layout["publication"] is False, "different_scope")
    raw, hints, margins, prior = [ui.artifact(k) for k in
                                  (uses.PHYSICAL, uses.HINTS, uses.MARGINS, ORIGINAL_USES)]
    origin = ui.artifact(raw["scope"])
    valid(raw["fitz"] == fitz.VersionBind and raw["binding"] == sha(Path(physical_quotation.__file__))
          and hints["scope"] == margins["scope"] == uses.PHYSICAL and margins["previous"] == uses.HINTS
          and margins["binding"] == sha(Path(revision_boxes.__file__))
          and prior["scope"] == uses.MARGINS and prior["program"] == sha(Path(uses.__file__)), "stale_rule")
    rule = key([sha(Path(__file__)), raw["binding"], margins["binding"], prior["program"],
                fitz.VersionBind, sha(Path(physical.__file__)), receipt["origin"], key(items)])
    older = ui.artifact(args.previous) if args.previous else None
    if older:
        valid(older["rule"] == rule and older["academic_acceptance"] is None
              and older["published"] is False, "stale_previous")
    pointers, details, selections, roles, sentences = {}, {}, {}, {}, {}
    stats, work, chains = Counter(), Counter(), {}

    def current():
        watch()
        fresh()
        valid(desk.last(BASE/review.STATUS) == head and desk.last(BASE/scan_dependencies.STATUS) == status
              and ui.compilation(ui.latest())[0] == source, "moved")

    for n, item in enumerate(items, 1):
        watch()
        ed = item["edition"]
        part = ui.artifact(receipt["books"][ed])
        valid(part["edition"] == ed and part["ordinal"] == n, "wrong_book")
        asset,parent,chain,depth = lineage(item,off,watch)
        chains[ed] = [chain,depth]
        if not part["entry"]["bindings"]:
            valid(not part["summary"]["counts"]["second"], "missing_records")
            continue
        current()
        book, records, _, _ = knowledge.reopen(item, access, part, watch)
        view = review.EditionReview(book, records, visible, watch)
        stats["indirect"] += int(depth>0)
        normalized, st1 = physical.verified(asset, book, watch)
        original, st2 = physical.verified(parent, book, watch)
        files = [book.snapshot, str(asset.pk), str(parent.pk), asset.sha256, len(book.pages)]
        if ed in raw["files"]:
            valid(files == raw["files"][ed], "different_file")
        pages = defaultdict(list)
        refs = {}
        for record in records:
            watch()
            valid(record["id"] not in off, "inactive")
            context = {r["id"]:r for r in record["context"]}
            for line in record["coverage"]:
                mid = line["id"]
                ref = context[mid]
                valid(mid not in off and mid not in refs and mid not in sentences, "duplicate")
                signature = [ed,record["id"],book_compilation.STATES[line["state"]],key(line["uses"]),
                             key("".join(book.verify(ref)))]
                if mid in origin["positions"]:
                    valid(signature == origin["positions"][mid], "changed_original")
                refs[mid] = ref
                for j, seg in enumerate(ref["segments"]):
                    pages[seg["page_number"]].append((ref,j))
        checked = defaultdict(dict)
        with fitz.open(str(original)) as pdf:
            valid(pdf.is_pdf and not pdf.needs_pass and pdf.page_count == len(book.pages), "wrong_document")
            for number, pairs in sorted(pages.items()):
                watch()
                pid = book.pages[number-1].key
                valid(pid not in off, "inactive_page")
                snap = RevisionPage.objects.get(pk=pid, document_revision_id=item["rev"])
                page = layer = None
                for ref, j in pairs:
                    watch()
                    mid = ref["id"]
                    token = identity(book, ref, j, snap, [files,chain], rule)
                    valid(token not in pointers, "duplicate_interval")
                    stamp = older["pointers"].get(token) if older else None
                    if stamp:
                        memo = ui.artifact(stamp)
                        valid(memo["token"] == token, "wrong_interval")
                        row = memo["row"]
                        work["reused"] += 1
                    elif mid in raw["results"]:
                        row = legacy(raw, hints, margins, book, ref, j, snap)
                        work["previously_located"] += 1
                    else:
                        if page is None:
                            page = pdf[number-1]
                            layer = physical_quotation.Layer.from_page(page)
                            physical.render(page, watch)
                            work["opened_pages"] += 1
                        row = resolve(book, ref, j, snap, page, layer)
                        work["new_segments"] += 1
                    state = validate(book, ref, j, row)
                    checked[mid][j] = row
                    stats["segments_"+state] += 1
                    if state == "pending":
                        details[token] = row["state"]
                        continue
                    if not stamp:
                        memo = dict(token=token, row=row)
                        stamp = key(memo)
                        store.put(stamp, memo)
                        valid(ui.artifact(stamp) == memo, "lost_location")
                    pointers[token] = stamp
                del page, layer, snap
        current()
        valid(normalized.stat() == st1 and original.stat() == st2, "file_replaced")
        for mid, ref in refs.items():
            rows = checked[mid]
            valid(set(rows) == set(range(len(ref["segments"]))), "incomplete")
            states = {validate(book, ref, j, v) for j,v in rows.items()}
            kind = "pending" if "pending" in states else "scan" if "scan" in states else "layer"
            sentences[mid] = kind
            stats["sentences_"+kind] += 1
            stats["cross_page"] += int(len({p["page_number"] for p in ref["segments"]}) > 1)
        for uid, entry in view.entries.items():
            watch()
            valid(uid not in roles and uid not in off, "unavailable_draft")
            roles[uid] = []
            states = set()
            for selected in entry["selected"]:
                ref, sentence, role = selected["ref"], selected["parent"], selected["role"]
                mid, rid = sentence["id"], ref["id"]
                valid(refs[mid] == sentence and rid not in off and mid not in off, "inactive_source")
                if sentences[mid] == "pending":
                    info, kind = [mid, None], "pending"
                else:
                    rows = checked[mid]
                    locators = uses.trace(book, ref, sentence, [rows[j] for j in range(len(rows))],
                                          {str(j):r for j,r in rows.items()}, {})
                    info = [mid, locators]
                    kind = "scan" if any(row[1] == "scan" for row in locators) else "layer"
                valid(selections.setdefault(rid, info) == info, "different_selection")
                states.add(kind)
                stats["citations_"+kind] += 1
                roles[uid].append([rid, role])
            stats["drafts_"+("pending" if "pending" in states else "scan" if "scan" in states
                              else "layer")] += 1
        stats.update(editions=1, pages=len(pages), checked_files=2)
        print("edition", n, "pages", len(pages), "sentences", len(refs), flush=True)
        del refs, view, checked, pages, records, book
        budget.measure(0,"physical")
    current()
    valid(roles.keys() == visible and len(sentences) == source["counts"]["second"]
          and len(selections) == head["counts"]["excerpts"]
          and sum(map(len, roles.values())) == head["counts"]["citations"]
          and prior["evidence"].items() <= selections.items() and prior["uses"].items() <= roles.items()
          and raw["results"].keys() <= sentences.keys() and layout["cases"].keys() <= sentences.keys(),
          "missing_check")
    for item in items:
        valid(list(lineage(item,off,watch)[2:])==chains[item["edition"]], "lineage_changed")
    stats["routes"] = len(chains)
    stats["indirect_routes"] = sum(depth>0 for _,depth in chains.values())
    state = dict(protocol="physical-refresh-2", chains=chains, rule=rule, source=source["checkpoint"],
                 knowledge=head["checkpoint"], layout=status["checkpoint"], pointers=pointers, counts=dict(stats),
                 uses=roles, evidence=selections, sentences=sentences, unresolved=details, published=False,
                 academic_acceptance=None, original=ORIGINAL_USES)
    uid = key(state)
    current()
    store.put(uid, state)
    valid(ui.artifact(uid) == state, "lost_report")
    current()
    store.event("physical-refresh", uid, "checked", **dict(work))
    print(uid, dict(stats), dict(work), flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--previous", help="Content id of a prior physical-refresh report")
    args = parser.parse_args()
    safe(lambda:protected("physical-refresh", False, lambda check,store:run(check,store,args)))

"""Verify pilot title glyphs without inventing an OCR position or approving a chapter."""
from collections import Counter
from pathlib import Path
from hashlib import sha256
import json
import math

from books import check_outline as audit, verify_physical
from contexts.session import protected, safe
from d2_discourse_plan import PILOT, key, sha, valid
from d2_ordered_wiki import sources
from d2_scholar_trial import limited

PARENT = "4071c4167e4b666964ba09de964c2d8bef6a0afec05afaa40f9484117f455597"


def verify(book, snap, page, layer, entry, row):
    from catalog.services.research import outline_evidence as oe, physical_quotation as glyph
    valid(oe.compare(book, entry, snap, page) == {k:v for k,v in row.items() if k != "review"},
          "moved_title")
    ref = row["anchor"]
    if snap.text_source != "embedded":
        return dict(state="scan")
    if row["block"] == "text":
        result = oe.revision_boxes.margin_layer(book, ref, 0, snap, page, layer)
        if result["state"] != "exact_after_margins":
            return dict(state="margin_unresolved")
        method = "margins"
    elif layer.text == snap.text and layer.geometry == oe.revision_boxes.validated_geometry(
            snap.geometry, source_page=page) and row["block"] in ("whole", "partial_or_many"):
        result = glyph.locate(book, ref, 0, layer)
        if result["state"] != "exact":
            return dict(state="missing_boxes")
        method = "direct"
    else:
        return dict(state="layer_unresolved")
    a, b, boxes = result["start"], result["end"], result["boxes"]
    valid(layer.text[a:b] == book.verify(ref)[0] and boxes and layer.page == row["page"], "different_text")
    position = entry.get("normalized_position")
    point = "page_only"
    if entry["precision"] == "position":
        point = "invalid"
        if isinstance(position, list) and len(position) == 2 and all(
                type(v) in (float, int) and math.isfinite(v) and 0 <= v <= 1 for v in position):
            delta = max(abs(x-y) for x,y in zip(position, boxes[0][:2]))
            point = "same" if delta <= .001 else "different"
    return dict(state=method, point=point, page=layer.page, ref=ref["id"], layer=oe.digest(layer.text),
                start=a, end=b, boxes=boxes, visual_confirmation=False, academic_acceptance=None)


def run(check, store):
    import fitz
    from catalog.models import Asset, RevisionPage
    from catalog.services import academic_reading as ar, page_geometry
    from catalog.services.research import outline_evidence as oe, physical_quotation as glyph
    watch, budget = limited(store, check)
    files = audit.inventory(watch)
    items, access, _, _, _, edits, off, fresh = sources(watch)
    parent = store.get(PARENT)
    code = [sha(Path(m.__file__)) for m in (oe, oe.revision_boxes, page_geometry, ar, verify_physical)]
    valid(key(parent) == PARENT and parent["inventory"] == audit.SEAL and parent["shelf"] == audit.SHA
          and parent["rule"] == key([audit.SHA, audit.SEAL, fitz.VersionBind, sha(Path(audit.__file__)),
                                      code, edits, sorted(off)]), "changed_inventory")
    rule = key([PARENT, sha(Path(__file__)), sha(Path(glyph.__file__))])
    outputs = {}
    for i in PILOT:
        fresh()
        item = items[i-1]
        ed = item["edition"]
        path = audit.FOLDER/f"{i:02}.json"
        raw = path.read_bytes()
        token, stamp = parent["receipts"][ed]
        data = store.get(token)
        valid(key(data) == stamp and sha256(raw).hexdigest() == files[path.name] == data["source"]["file"],
              "changed_book")
        proposal = json.loads(raw)
        book = ar.authorized_volume(item, access, watch)
        oe.bind(book, proposal, i, off)
        valid(book.snapshot == data["source"]["snapshot"], "changed_revision")
        asset = Asset.objects.get(pk=item["asset"], edition_id=ed, kind=Asset.Kind.NORMALIZED)
        file, stat = verify_physical.verified(asset, book, watch)
        samples, counts = {}, Counter()
        with fitz.open(str(file)) as pdf:
            valid(pdf.is_pdf and not pdf.needs_pass and pdf.page_count == len(book.pages), "wrong_pdf")
            last = None
            for j, (entry, row) in enumerate(zip(proposal["proposed"], data["rows"], strict=True)):
                watch()
                if row["anchor"] is None:
                    counts["no_span"] += 1
                    continue
                valid(row["anchor"]["id"] not in off and row.get("heading") not in off, "withdrawn")
                n = row["page"]
                if n != last:
                    page = pdf[n-1]
                    snap = RevisionPage.objects.get(pk=book.pages[n-1].key, document_revision_id=item["rev"])
                    layer = glyph.Layer.from_page(page) if snap.text_source == "embedded" else None
                    last = n
                sample = verify(book, snap, page, layer, entry, row)
                counts[sample["state"]+"_"+sample.get("point","unknown")] += 1
                samples[str(j)] = sample
        valid(file.stat() == stat and sum(counts.values()) == len(proposal["proposed"]), "changed_file")
        fresh()
        result = dict(rule=rule, edition=ed, baseline=stamp, samples=samples, counts=dict(counts))
        outputs[str(i)] = key(result)
        store.put(key(result), result)
        print(i, dict(counts), flush=True)
        budget.measure(0, "outline-glyphs")
        del book
    fresh()
    report = dict(parent=PARENT, rule=rule, pilots=outputs, publication=False, academic_acceptance=None)
    store.put(key(report), report)
    print(key(report), flush=True)


if __name__ == "__main__":
    safe(lambda:protected("outline-glyphs", False, run))

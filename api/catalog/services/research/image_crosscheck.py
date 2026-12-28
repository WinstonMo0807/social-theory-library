"""Compare local OCR witnesses spatially. No text, scores or automatic replacements in results."""
import math
from collections import Counter

from ..academic_reading import digest, ensure
from ..page_geometry import normalized_bbox, validated_geometry

VERSION = "image-crosscheck-1"


def vision_box(box):
    ensure(isinstance(box, list) and len(box) == 4 and all(
        type(v) in (float, int) and math.isfinite(v) for v in box), "bad_coordinates")
    x, y, w, h = box
    ensure(0 <= x < x+w <= 1.000001 and 0 <= y < y+h <= 1.000001, "off_page")
    return x, 1-y-h, x+w, 1-y


def overlaps(a, b):
    for k in (0, 1):
        shared = min(a[k+2], b[k+2])-max(a[k], b[k])
        if shared <= 0 or shared*2 < min(a[k+2]-a[k], b[k+2]-b[k]):
            return False
    return True


def compare(book, snap, page, reply):
    n = snap.page_number
    source = book.pages[n-1]
    ensure(str(snap.pk) == source.key and str(snap.document_revision_id) == book.source["rev"]
           and snap.text_source == "ocr" and source.checksum == snap.content_hash
           and snap.text == source.text and n == page.number+1 and reply["pdfSha256"] == book.source["asset_hash"]
           and type(reply["page"]) is int and reply["page"] == n, "changed_source")
    space = validated_geometry(snap.geometry, source_page=page)
    # The existing native recognizer uses the PDF media box with the origin at bottom left.
    ensure(space and space["coordinate_space"] == "rendered_pixels" and page.rotation == 0
           and page.mediabox == page.cropbox == page.rect and page.first_annot is None
           and not page.first_widget, "unsupported_frame")
    ensure(isinstance(reply["observations"], list) and 0 < len(reply["observations"]) <= 4096,
           "no_usable_observations")
    obs, mapped = [], {}
    for item in reply["observations"]:
        ensure(isinstance(item["text"], str) and item["text"].strip() and
               type(item["confidence"]) in (int, float) and 0 <= item["confidence"] <= 1, "bad_observation")
        obs.append((vision_box(item["bbox"]), item["text"]))
    used = Counter()
    for block in snap.blocks:
        uid = block["id"]
        rect = normalized_bbox(block["bbox"], space)
        ensure(rect and uid not in mapped and block["text"].strip(), "changed_layout")
        ids = [i for i, (r, _) in enumerate(obs) if overlaps(rect, r)]
        mapped[uid] = (ids, block["text"])
        used.update(ids)
    states = {}
    for uid, (ids, text) in mapped.items():
        if not ids:
            state = "not_aligned"
        elif len(ids) != 1 or used[ids[0]] != 1:
            state = "segmentation"
        else:
            alternative = obs[ids[0]][1]
            if alternative == text:
                state = "same"
            elif "".join(alternative.split()) == "".join(text.split()):
                state = "spaces"
            else:
                state = "different"
        states[uid] = state
    return dict(version=VERSION, page=source.key, snapshot=book.snapshot, content=snap.content_hash,
                layout=digest([snap.blocks, snap.geometry]), rendering=digest(reply), observations=len(obs),
                unmatched=len(obs)-len(used), states=states, visual_review=None, approved=False)

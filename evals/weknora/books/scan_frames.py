"""Verify OCR blocks in both PDF coordinate systems for subpixel box discrepancies only."""
from collections import Counter
import math

from catalog.services.academic_reading import digest, ensure
from catalog.services.page_geometry import normalized_bbox, validated_geometry
from catalog.services.research import image_crosscheck as comparison


def frame(page, snap):
    geometry = validated_geometry(snap.geometry,source_page=page)
    ensure(geometry and geometry["coordinate_space"]=="rendered_pixels" and page.rotation==0
           and page.first_annot is None and not page.first_widget and snap.text_source=="ocr",
           "unsupported_frame")
    if page.mediabox==page.cropbox==page.rect:
        return None
    media,crop,display = page.mediabox,page.cropbox,page.rect
    ensure(media.x0==media.y0==display.x0==display.y0==0 and min(media.width,media.height)>0,
           "unsupported_origin")
    # PDFKit scales by at most three. Require less than 0.01 pixel at both raster scales.
    scale = max(3, geometry["render_dpi"]/72)
    delta = max(abs(a-b) for box in (crop,display) for a,b in zip(media,box,strict=True))
    ensure(all(math.isfinite(x) for box in (media,crop,display) for x in box)
           and 0<delta*scale<.01, "unsupported_crop")
    return [list(box) for box in (media,crop,display)]


def compare(book,snap,page,reply,boxes):
    ensure(boxes and boxes==frame(page,snap), "changed_crop")
    n = snap.page_number
    source = book.pages[n-1]
    ensure(str(snap.pk)==source.key and str(snap.document_revision_id)==book.source["rev"]
           and source.checksum==snap.content_hash and snap.text==source.text and n==page.number+1
           and reply["pdfSha256"]==book.source["asset_hash"] and type(reply["page"]) is int
           and reply["page"]==n, "changed_source")
    ensure(isinstance(reply["observations"],list) and 0<len(reply["observations"])<=4096,
           "no_usable_observations")
    observations = []
    for row in reply["observations"]:
        ensure(isinstance(row["text"],str) and row["text"].strip() and
               type(row["confidence"]) in (int,float) and 0<=row["confidence"]<=1, "bad_observation")
        observations.append((comparison.vision_box(row["bbox"]),row["text"]))
    media,crop,display = boxes
    mapped,used = {},Counter()
    for block in snap.blocks:
        uid = block["id"]
        rect = normalized_bbox(block["bbox"],snap.geometry)
        ensure(rect and uid not in mapped and block["text"].strip(), "changed_layout")
        # Top-left fractions of the displayed crop -> top-left fractions of the media box.
        aligned = [(crop[k%2]+v*display[2+k%2])/media[2+k%2] for k,v in enumerate(rect)]
        ids = [i for i,(b,_) in enumerate(observations) if comparison.overlaps(aligned,b)]
        ensure(ids==[i for i,(b,_) in enumerate(observations) if comparison.overlaps(rect,b)],
               "ambiguous_alignment")
        mapped[uid] = ids,block["text"]
        used.update(ids)
    states = {}
    for uid,(ids,text) in mapped.items():
        if not ids:
            state = "not_aligned"
        elif len(ids)>1 or used[ids[0]]!=1:
            state = "segmentation"
        else:
            other = observations[ids[0]][1]
            state = ("same" if other==text else "spaces" if "".join(other.split())=="".join(text.split())
                     else "different")
        states[uid] = state
    return dict(version="subpixel-1",frame=digest(boxes),page=source.key,snapshot=book.snapshot,
                content=snap.content_hash,layout=digest([snap.blocks,snap.geometry]),rendering=digest(reply),
                observations=len(observations),unmatched=len(observations)-len(used),states=states,
                visual_review=None,approved=False)

"""Use the pinned CPU recognizer to check individual PDF lines already located by Vision."""

import argparse
import hashlib
import json
import time
import unicodedata
from pathlib import Path

import fitz
from PIL import Image

from rapid_models import MODEL_REVISION
from rapid_runtime import load_engine


def compact(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def verify(pdf, receipt, models):
    import re

    with pdf.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != receipt["pdf_sha256"]:
            raise ValueError("识别所用 PDF 与登记版本不符。")
    clock = time.monotonic()
    engine = load_engine(models, 2)
    boxes = {}
    rows = []
    with fitz.open(pdf) as doc:
        for witness in receipt["locations"]:
            page_no = witness["page"]
            box = tuple(witness["bbox"])
            key = (page_no, box)
            if key not in boxes:
                page = doc[page_no - 1]
                x, y, w, h = box
                size = page.rect
                top, bottom = 1 - y - h, 1 - y
                clip = (
                    fitz.Rect(
                        x * size.width,
                        top * size.height - 0.8,
                        (x + w) * size.width,
                        bottom * size.height + 0.8,
                    )
                    & size
                )
                pixels = page.get_pixmap(
                    matrix=fitz.Matrix(3, 3),
                    clip=clip,
                    colorspace=fitz.csRGB,
                    alpha=False,
                )
                patch = Image.frombytes(
                    "RGB", (pixels.width, pixels.height), pixels.samples
                )
                result = engine(patch, use_det=False, use_cls=False, use_rec=True)
                texts, scores = result.txts, result.scores
                boxes[key] = (
                    (texts[0], float(scores[0])) if texts and scores else ("", 0.0)
                )
            second, confidence = boxes[key]
            reading = compact(witness["reading"])
            # 90年代 cannot match 1990年代. A 90年 duration cannot match 90年代.
            exact = re.search(
                r"(?<![0-9])" + re.escape(reading) + r"(?![0-9代])", compact(second)
            )
            rows.append(
                {
                    **witness,
                    "second_reader": MODEL_REVISION,
                    "second_text": second,
                    "second_confidence": confidence,
                    "readers_agree": bool(confidence >= 0.85 and exact),
                }
            )
    return {
        **receipt,
        "locations": rows,
        "same_image_lines": len(boxes),
        "second_reader_seconds": time.monotonic() - clock,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在原 PDF 上复核已定位的年代。")
    for key in ["pdf", "receipt", "models", "output"]:
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    result = verify(args.pdf, json.loads(args.receipt.read_text()), args.models)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))

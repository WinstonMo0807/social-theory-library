"""Locate dates from an independent page-image reading without replacing revision text."""

import re
import unicodedata

from rapidfuzz import fuzz

PERIOD = re.compile(r"(?<![\d])(?:[12]\d{3}|\d{2})\s*年(?:代)?")
CHINESE_OR_LATIN = re.compile(r"[\w\u3400-\u9fff]", re.UNICODE)


def compact(value):
    chars, positions = [], []
    for i, ch in enumerate(value):
        for normalized in unicodedata.normalize("NFKC", ch):
            if CHINESE_OR_LATIN.match(normalized):
                chars.append(normalized)
                positions.append(i)
    return "".join(chars), positions


def locate_numeric_lines(page_text, observation, *, minimum_confidence=0.8):
    """A unique surrounding phrase on one side and similarity over the full line bind the location."""
    original, positions = compact(page_text)
    text = observation["text"]
    clean_line, _ = compact(text)
    if (
        not clean_line
        or not positions
        or observation["confidence"] < minimum_confidence
    ):
        return []
    located = []
    for match in PERIOD.finditer(unicodedata.normalize("NFKC", text)):
        line = unicodedata.normalize("NFKC", text)
        before, _ = compact(line[: match.start()])
        after, _ = compact(line[match.end() :])
        flanks = [
            phrase
            for phrase in (before[-9:], after[:9])
            if len(phrase) >= 5 and original.count(phrase) == 1
        ]
        if not flanks:
            continue
        alignment = fuzz.partial_ratio_alignment(clean_line, original)
        if not alignment or alignment.score < 78 or not alignment.dest_end:
            continue
        target = original[alignment.dest_start : alignment.dest_end]
        if not all(f in target for f in flanks):
            continue
        start, end = (
            positions[alignment.dest_start],
            positions[alignment.dest_end - 1] + 1,
        )
        located.append(
            {
                "image_text": text,
                "reading": match.group().strip(),
                "source_start": start,
                "source_end": end,
                "source_exact": page_text[start:end],
                "bbox": observation["bbox"],
                "ocr_confidence": observation["confidence"],
                "alignment": round(alignment.score, 2),
            }
        )
    return located


def date_witnesses(revision, output, *, independent_read=False):
    import json

    page_text = dict(revision.page_snapshots.values_list("page_number", "text"))
    result = []
    for line in output.splitlines():
        page = json.loads(line)
        number = page["page"]
        if page["pdfSha256"] != revision.asset.sha256 or number not in page_text:
            raise ValueError("识别结果与当前 PDF 的版本或页码不符。")
        for item in page["observations"]:
            bounds = item["bbox"]
            if len(bounds) != 4 or not all(
                type(v) in (float, int) and 0 <= v <= 1.00001 for v in bounds
            ):
                continue
            for entry in locate_numeric_lines(
                page_text[number],
                item,
                minimum_confidence=0.5 if independent_read else 0.8,
            ):
                result.append(
                    {"page": number, "pdf_sha256": page["pdfSha256"], **entry}
                )
    return result


def review_locations(run):
    """Read only this revision's locally prepared, image-grounded review receipts."""
    import json
    import os
    from pathlib import Path

    directory = os.environ.get("STL_COMPILATION_IMAGE_WITNESSES", "")
    if not directory:
        return []
    revision = run.document_revision
    path = Path(directory) / (str(revision.pk) + ".json")
    if not path.is_file():
        return []
    receipt = json.loads(path.read_text())
    if (
        receipt["revision"] != str(revision.pk)
        or receipt["pdf_sha256"] != revision.asset.sha256
    ):
        raise ValueError("年代复查记录与当前 PDF 不一致。")
    relevant = revision.page_snapshots.filter(
        page_number__in=receipt["pages"]
    ).values_list("page_number", "text")
    pages = dict(relevant)
    usable = []
    for row in receipt["locations"]:
        text = pages.get(row["page"], "")
        start, end = row["source_start"], row["source_end"]
        if (
            row["pdf_sha256"] == revision.asset.sha256
            and 0 <= start < end <= len(text)
            and text[start:end] == row["source_exact"]
        ):
            usable.append(row)
    return usable


def recover_printed_dates(row, witnesses):
    """Recover an exact damaged date only when both readers agree at its position."""
    from .intelligence_claim_check import BROKEN_DATE

    evidence = []
    pattern = re.compile(BROKEN_DATE.pattern + "代?")

    def repair(match):
        start, end = row.start + match.start(), row.start + match.end()
        left, _ = compact(row.text[: match.start()])
        right, _ = compact(row.text[match.end() :])
        unit = "年代" if match.group().endswith("年代") else "年"
        alternatives = {}
        for witness in witnesses:
            if (
                not witness.get("readers_agree")
                or witness["second_confidence"] < 0.95
                or not witness["source_start"] <= start < end <= witness["source_end"]
                or not witness["reading"].endswith(unit)
            ):
                continue
            reading, _ = compact(witness["reading"])
            flanks = [
                s
                for side, s in [("left", left[-6:]), ("right", right[:6])]
                if len(s) >= 4
                and all(
                    ((s + reading) if side == "left" else (reading + s))
                    in compact(witness[key])[0]
                    for key in ("image_text", "second_text")
                )
            ]
            if flanks:
                alternatives[reading] = witness
        if len(alternatives) != 1:
            return match.group()
        date, proof = next(iter(alternatives.items()))
        evidence.append(
            {
                "page": row.page,
                "start": start,
                "end": end,
                "reading": date,
                **{
                    k: proof[k]
                    for k in (
                        "pdf_sha256",
                        "bbox",
                        "image_text",
                        "second_text",
                        "second_reader",
                        "second_confidence",
                    )
                },
            }
        )
        return date

    return pattern.sub(repair, row.text), evidence

"""Use the native page-image reader on damaged dates without changing catalog text."""

import json
from pathlib import Path
import re
import subprocess
import tempfile

from django.core.management.base import BaseCommand, CommandError

from catalog.models import DocumentRevision
from catalog.services.intelligence_claim_check import BROKEN_DATE
from catalog.services.intelligence_image_witness import date_witnesses


class Command(BaseCommand):
    help = "从同一 PDF 的页面图像复查损坏的年代文字。"

    def add_arguments(self, parser):
        parser.add_argument("--revision", required=True)
        parser.add_argument("--recognizer", type=Path, required=True)
        parser.add_argument("--directory", type=Path, required=True)
        parser.add_argument("--ocr-python", type=Path)
        parser.add_argument("--ocr-models", type=Path)

    def handle(self, revision, recognizer, directory, **kwargs):
        ocr_python, ocr_models = kwargs.get("ocr_python"), kwargs.get("ocr_models")
        if bool(ocr_python) != bool(ocr_models):
            raise CommandError("复核图像需要同时指定 OCR 运行程序和模型目录。")
        rev = DocumentRevision.objects.select_related("asset").get(pk=revision)
        pages = [
            n
            for n, text in rev.page_snapshots.order_by("page_number").values_list(
                "page_number", "text"
            )
            if BROKEN_DATE.search(text) or re.search(r"(?<!\d)0\d{3}\s*年", text)
        ]
        if not pages:
            self.stdout.write("没有发现需要回看 PDF 的乱码年代。")
            return
        try:
            path = rev.asset.file.path
        except (NotImplementedError, ValueError) as exc:
            raise CommandError("本机需要先取得这个版本的 PDF。") from exc
        result = subprocess.run(
            [str(recognizer), path, rev.asset.sha256, *map(str, pages)],
            capture_output=True,
            timeout=120 * len(pages),
        )
        if result.returncode:
            raise CommandError("页面识别失败。请核对原 PDF 和本机识别程序。")
        rows = date_witnesses(
            rev, result.stdout.decode("utf-8"), independent_read=bool(ocr_python)
        )
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / (str(rev.pk) + ".json")
        receipt = {
            "revision": str(rev.pk),
            "pdf_sha256": rev.asset.sha256,
            "pages": pages,
            "locations": rows,
        }
        if rows and ocr_python:
            checker = (
                Path(__file__).resolve().parents[4]
                / "ocr_service"
                / "verify_image_readings.py"
            )
            with tempfile.TemporaryDirectory(dir=directory) as scratch:
                one, two = Path(scratch) / "first.json", Path(scratch) / "second.json"
                one.write_text(json.dumps(receipt, ensure_ascii=False))
                checked = subprocess.run(
                    [
                        str(ocr_python),
                        str(checker),
                        "--pdf",
                        path,
                        "--receipt",
                        str(one),
                        "--models",
                        str(ocr_models),
                        "--output",
                        str(two),
                    ],
                    capture_output=True,
                    timeout=120 * len(pages),
                )
                if checked.returncode:
                    raise CommandError("第二次图像识别失败，已保留上次的复查记录。")
                receipt = json.loads(two.read_text())
                receipt["locations"] = [
                    row
                    for row in receipt["locations"]
                    if row["ocr_confidence"] >= 0.8
                    or (row["readers_agree"] and row["second_confidence"] >= 0.95)
                ]
        with tempfile.NamedTemporaryFile(
            "w", dir=directory, delete=False, encoding="utf-8"
        ) as stream:
            json.dump(receipt, stream, ensure_ascii=False)
        Path(stream.name).replace(destination)
        self.stdout.write(
            f"{len(pages)} 页中有 {len(receipt['locations'])} 处日期能对上原文位置。"
        )

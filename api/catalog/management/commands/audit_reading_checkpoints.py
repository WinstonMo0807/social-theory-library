"""A read-only, two-part check of fixed scholarly claims and their registered speakers."""

import hashlib
import json
import re
import time
from dataclasses import replace
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from rapidfuzz import fuzz

from catalog.services.intelligence_provider import configuration, identity, map_analysis
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIProviderRateLimited


def compact(text):
    return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text).strip()


def records(drafts):
    result = []
    for index, proposal in enumerate(drafts["proposals"]):
        if proposal["kind"] != "assertion":
            continue
        p = proposal["payload"]
        pages = {
            s["page_number"]
            for e in p["evidence"]
            if e["stance"] == "supports"
            for s in e["segments"]
        }
        frames = p["social_context"]["attributions"]
        result.append(
            {
                "id": str(index),
                "pages": sorted(pages),
                "body": compact(p["text"]),
                "voice": [f["reason"] for f in frames],
                "mode": [f["speech_mode"] for f in frames],
            }
        )
    return result


def choices(rows, criterion, scores):
    local = {r["id"]: r for r in rows if set(r["pages"]).intersection(criterion[:-2])}
    picked = {}
    # Short list items and nested quotations may rank below a long, topical paragraph.
    for clause in criterion_clauses(criterion[-1]):
        element = re.split(r"分为|包括|分别是|标志为|可归为", clause)[-1]
        ranked = sorted(local.values(), key=lambda r: fuzz.partial_ratio(element, r["body"]), reverse=True)
        for row in ranked[:2]:
            picked[row["id"]] = row
    for score in scores:
        for field in ("with_role", "content"):
            for index in (score.get(field) or {}).get("ids", []):
                if str(index) in local:
                    picked[str(index)] = local[str(index)]
    for row in sorted(
        local.values(),
        key=lambda r: fuzz.partial_ratio(criterion[-1], r["body"]),
        reverse=True,
    ):
        picked.setdefault(row["id"], row)
    return list(picked.values())[:18]


def criterion_clauses(statement):
    """A clause introducing an explicit list needs evidence for every item."""
    parts = []
    for clause in re.split("[，；。]", statement):
        clause = clause.strip()
        if not clause:
            continue
        match = re.fullmatch(
            r"(.{1,50}?(?:分为|包括|分别是|标志为|可归为))(.+、.+)", clause
        )
        if not match:
            parts.append(clause)
            continue
        enumerated = [v.strip() for v in match[2].split("、")]
        if len(enumerated) >= 2 and all(1 < len(v) < 30 for v in enumerated):
            parts.extend(match[1] + item for item in enumerated)
        else:
            parts.append(clause)
    return list(dict.fromkeys(parts))


def grade(criterion, selected, narrator, earlier=""):
    statement, speaker = criterion[-1], criterion[-2]
    parts = criterion_clauses(statement)
    origin = speaker.split("／")[0].removesuffix("等")

    def confirms(row, part):
        if row is None:
            return False
        voices = row["voice"]
        if origin in {"本文作者", narrator} or re.search(
            r"(?:本文)?作者(?:补充|另指出|反驳|另认为)", part
        ):
            return voices == ["本文作者"]
        if not any(origin in name for name in voices[1:]):
            return False
        if "／引" in speaker:
            secondary = speaker.split("／引", 1)[1].split("／", 1)[0]
            refers_to_inner = secondary in part and bool(re.search(
                r"(?:援引|转引|引用|引述|所说|所讲|所言)", part))
            if len(voices) < 2 or origin not in voices[1]:
                return False
            if refers_to_inner:
                return len(voices) == 3 and secondary in voices[2]
            if len(voices) != 2:
                return False
        return "解读" not in speaker or row["mode"][0] == "author_analysis"

    def supports_detail(row, part):
        if row is None:
            return False
        body = re.sub(r"\s+", "", row["body"])
        if re.search(r"(?:只|仅)(?:适用|限|在)", part):
            if not re.search(r"只|仅|限于|限在|才|唯有|\bonly\b", row["body"], re.I):
                return False
        item = re.search(r"(?:分为|包括|分别是|标志为|可归为)(.{2,30})$", part)
        if item and not any(item[1][i:i+2] in body for i in range(len(item[1])-1)):
            return False
        return True

    clean_history = re.sub(r"\s+", "", earlier)
    anchors = re.findall(
        r"(?<![0-9])(?:[12][0-9]{3}|[0-9]{2})年代(?:[前中后]期)?", clean_history
    )
    text = " ".join(re.sub(r"\s+", "", r["body"]) for r in selected if r)
    missing = [v for v in anchors if v not in text]
    details = [supports_detail(row, part) for row, part in zip(selected, parts, strict=True)]
    match = [confirms(row, part) for row, part in zip(selected, parts, strict=True)]
    score = (
        "完整" if all(match) and all(details) and not missing else "部分" if any(selected) else "遗漏"
    )
    return {
        "grade": score,
        "missing_dates": missing,
        "clauses": [
            {
                "statement": part,
                "record": row["id"] if row else None,
                "voice_matches": ok,
                "detail_present": supported,
            }
            for part, row, ok, supported in zip(parts, selected, match, details, strict=True)
        ],
    }


class Command(BaseCommand):
    help = "按原题单复查草稿内容和发言者。仅写入本机复查结果。"

    def add_arguments(self, parser):
        for flag in ("drafts", "rubric", "scores", "output"):
            parser.add_argument("--" + flag, type=Path, required=True)
        parser.add_argument("--previous", type=Path)
        parser.add_argument("--case", required=True)
        parser.add_argument("--narrator", required=True)
        parser.add_argument("--profile", required=True)
        parser.add_argument("--prefix", default="A")

    def handle(self, **args):
        def sha(p):
            return hashlib.sha256(p.read_bytes()).hexdigest()

        def read(p):
            return json.loads(p.read_text())

        drafts, rubric, scores = (read(args[k]) for k in ("drafts", "rubric", "scores"))
        if (
            scores.get("drafts_sha256") != sha(args["drafts"])
            or scores.get("rubric_sha256") != sha(args["rubric"])
            or not scores.get("controls_passed")
        ):
            raise CommandError("CPU 复查记录与本次草稿、题单不符，或对照样例未通过。")
        cfg = replace(configuration(args["profile"]), max_output_tokens=650)
        from urllib.parse import urlparse

        if (
            not cfg.enabled
            or cfg.public_endpoint
            or urlparse(cfg.base_url).hostname not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise CommandError("请选择本机已启用的复查模型。")
        text_rows = records(drafts)
        guide = rubric[args["case"]]
        previous = (
            {v["id"]: v for v in read(args["previous"])[args["case"]]}
            if args["previous"]
            else {}
        )
        by_id = {v["id"]: v["best"] for v in scores["rows"]}
        prompt = (
            "逐个核对题单中的实质判断。每个片段选最直接的一条草稿编号。没有支持选“无”。"
            "遗漏一个限定不会抹去其余有依据的判断。只看正文。同一主题或相反方向不算支持。"
            "登记的说话者另由程序核对。"
        )
        dest = args["output"]
        signature = digest(
            [
                sha(args["drafts"]),
                sha(args["rubric"]),
                sha(args["scores"]),
                sha(args["previous"]) if args["previous"] else "",
                identity(cfg),
                prompt,
                "individual-clauses-scoped-speaker-v5",
                args["case"],
                args["narrator"],
                args["prefix"],
            ]
        )
        state = read(dest) if dest.is_file() else {}
        if state and state.get("signature") != signature:
            raise CommandError("输出文件属于另一份草稿或配置。请另选文件名。")
        state.update(signature=signature, model=cfg.model, revision=drafts["revision"])
        saved = state.setdefault("results", {})

        def store():
            temp = dest.with_suffix(dest.suffix + ".tmp")
            temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
            temp.replace(dest)

        def evaluate(key, rule, options, old_note=""):
            if key in saved:
                return saved[key]
            parts = criterion_clauses(rule[-1])
            if not options:
                saved[key] = grade(rule, [None] * len(parts), args["narrator"], old_note)
                store()
                return saved[key]
            fields = {
                f"p{i}": {"type": "string", "enum": ["无", *(r["id"] for r in options)]}
                for i in range(len(parts))
            }
            shape = {
                "type": "object",
                "properties": fields,
                "required": list(fields),
                "additionalProperties": False,
            }
            lookup = {r["id"]: r for r in options}
            packet = {
                "完整题单": rule[-1],
                "待核片段": dict(zip(fields, parts)),
                "草稿正文": {k: v["body"] for k, v in lookup.items()},
            }
            while True:
                try:
                    result = map_analysis(
                        cfg, prompt, json.dumps(packet, ensure_ascii=False), shape
                    )
                    break
                except AIProviderRateLimited:
                    time.sleep(4)
            if set(result.data) != set(fields):
                raise CommandError("模型未逐项返回编号。")
            if any(v != "无" and v not in lookup for v in result.data.values()):
                raise CommandError("模型选了草稿之外的编号。")
            saved[key] = grade(
                rule,
                [lookup.get(result.data[k]) for k in fields],
                args["narrator"],
                old_note,
            )
            store()
            return saved[key]

        fact = "两次春季调查得出了不同结果，作者限定结论只适用于春季。"
        controls = [
            ("完整", fact, ["本文作者"]),
            ("遗漏", "书店周日休息。", ["本文作者"]),
            ("部分", fact, ["本文作者", "张三"]),
            ("部分", "两次春季调查得出了不同结果。", ["本文作者"]),
        ]
        for i, (expected, body, voices) in enumerate(controls):
            result = evaluate(
                f"control-{i}",
                ["本文作者", fact],
                [
                    {
                        "id": "6",
                        "body": body,
                        "voice": voices,
                        "mode": ["author_analysis"],
                    }
                ],
            )
            if result["grade"] != expected:
                raise CommandError("模型没有区分完整、无关、错署名和漏限定的样例。")
        state["controls_passed"] = True
        for n, rule in enumerate(guide, 1):
            key = f"{args['prefix']}{n:02d}"
            evaluate(
                key,
                rule,
                choices(text_rows, rule, by_id[key]),
                previous.get(key, {}).get("finding", ""),
            )
        store()
        self.stdout.write(f"已逐项核对 {len(guide)} 项。")

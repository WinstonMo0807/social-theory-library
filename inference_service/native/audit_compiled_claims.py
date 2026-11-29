"""Compare a frozen rubric with exported drafts, without reading source books into a model service."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import time

from rapidfuzz import fuzz

from source_entailment import SourceEntailment


def declares_speaker(criterion, narrator, voices):
    """Match the stored narrator, intermediary and original authors in the given order."""

    def latin_names(text):
        return re.findall(r"\b[A-Z][A-Za-z'’\-]+\b", text)

    parts = criterion.split("／")
    origin = parts[0].removesuffix("等")
    if "转引" in criterion and "经" in criterion and len(voices) >= 3:
        originals, via = criterion.split("经", 1)
        outside, inside = latin_names(via), latin_names(originals)
        return bool(
            outside
            and inside
            and all(n in voices[1] for n in outside)
            and all(any(n in v for v in voices[2:]) for n in inside)
        )
    if origin in {narrator, "本文作者"}:
        if len(parts) == 1:
            return voices == ["本文作者"]
        if len(parts) >= 2 and len(voices) >= 2 and parts[1] in voices[1]:
            return len(parts) == 2 or (
                len(voices) >= 3
                and (not re.search(r"两(?:项|部|位|次)", parts[2]) or len(voices) >= 4)
            )
        return False
    return any(origin in v for v in voices[1:]) and all(
        any(tag[1:] in v for v in voices[2:])
        for tag in parts[1:]
        if tag.startswith("引")
    )


def main():
    parser = argparse.ArgumentParser(
        description="复查已生成的论点及其发言者；结果只供核对。"
    )
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--rubric", type=Path, required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--prefix", default="A")
    parser.add_argument("--narrator", required=True)
    parser.add_argument("--drafts", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    clock = time.monotonic()
    nli = SourceEntailment(args.model_dir)
    rubric = json.loads(args.rubric.read_text())[args.case]
    measure = json.loads(args.drafts.read_text())

    def clean(v):
        return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", v).strip()

    rows = []
    for n, row in enumerate(measure["proposals"]):
        p = row["payload"]
        ev = [
            s for e in p["evidence"] if e["stance"] == "supports" for s in e["segments"]
        ]
        parts = p["social_context"]["attributions"]
        rows.append(
            {
                "id": n,
                "text": clean(p["text"]),
                "pg": set(s["page_number"] for s in ev),
                "role": [x["reason"] for x in parts],
                "at": min((s["page_number"], s["start"]) for s in ev),
            }
        )
    rows.sort(key=lambda x: x["at"])
    controls = nli.score(
        [
            ("这条街在雨季有积水，并且只有雨季会封闭。", "这条街在雨季有积水。"),
            ("这条街在雨季有积水。", "图书馆今天还开放。"),
            ("这条街在雨季有积水。", "这条街在雨季从未有过积水。"),
        ]
    )
    print("controls", [max(s, key=s.get) for s in controls], flush=True)
    # Separate content and stored attribution. No source passage outside an actual draft can earn credit.
    answers = []
    for number, item in enumerate(rubric, 1):
        pages = set(item[:-2])
        speaker = item[-2]
        narrator = args.narrator
        candidates = []
        for i, start in enumerate(rows):
            if not pages.intersection(start["pg"]):
                continue
            group = []
            for nxt in rows[i : i + 3]:
                if (
                    not pages.intersection(nxt["pg"])
                    or len(group)
                    and max(nxt["pg"]) - min(group[-1]["pg"]) > 1
                ):
                    break
                group.append(nxt)
                # Combining unrelated speakers hides attribution. Use separately declared voices for other clauses.
                if any(r["role"] != start["role"] for r in group):
                    break
                txt = " ".join(r["text"] for r in group)
                if not txt.strip():
                    continue
                ids = tuple(r["id"] for r in group)
                role = declares_speaker(speaker, narrator, start["role"])
                candidates.append((ids, txt, role, start["role"]))
        reference = item[-1]
        clauses = list(
            dict.fromkeys(
                [
                    reference,
                    *[p for p in re.split("[，；。]", reference) if len(p) >= 5],
                ]
            )
        )
        best = []
        for ref in clauses:
            ranked = sorted(
                candidates, key=lambda c: fuzz.partial_ratio(ref, c[1]), reverse=True
            )
            # A different registered speaker remains visible in the diagnostics.
            chosen = list(
                dict.fromkeys(
                    [c[0] for c in [*ranked[:10], *[q for q in ranked if q[2]][:8]]]
                )
            )
            byid = {c[0]: c for c in ranked}
            selected = [byid[x] for x in chosen]
            scores = nli.score([(c[1], ref) for c in selected]) if selected else []
            records = sorted(
                [
                    {
                        "ids": c[0],
                        "score": round(s["entailment"], 4),
                        "role_ok": c[2],
                        "voices": c[3],
                    }
                    for c, s in zip(selected, scores)
                    if s
                ],
                key=lambda r: r["score"],
                reverse=True,
            )
            best.append(
                {
                    "phrase": ref,
                    "content": records[0] if records else None,
                    "with_role": next((r for r in records if r["role_ok"]), None),
                }
            )
        out = {"id": f"{args.prefix}{number:02d}", "best": best}
        answers.append(out)
        print(out["id"], (best[0]["with_role"] or {}).get("score"), flush=True)
    result = {
        "rubric_sha256": hashlib.sha256(args.rubric.read_bytes()).hexdigest(),
        "drafts_sha256": hashlib.sha256(args.drafts.read_bytes()).hexdigest(),
        "model": args.model_dir.name,
        "controls": controls,
        "elapsed_s": time.monotonic() - clock,
        "controls_passed": [max(s, key=s.get) for s in controls]
        == ["entailment", "neutral", "contradiction"],
        "rows": answers,
    }
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()

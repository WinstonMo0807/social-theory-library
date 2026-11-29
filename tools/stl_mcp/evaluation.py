"""Grouped, versioned evaluation accounting; never generates gold labels.

Inputs are authorized human records and actual model/receipt outputs. Fixtures,
model self-ratings and absent judgments cannot become measured quality.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

VERSION = "stl.social-evaluation.v1"
TASKS = {"attribution", "negation", "condition", "sense", "classification", "citation_support", "retrieval", "workflow"}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def grouped_manifest(records, *, salt):
    """Connected components include all works, translations and near duplicates."""
    parent = {}
    def root(key):
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key
    def join(left, right):
        a, b = sorted((root(left), root(right)))
        parent[b] = a
    samples = {}
    for row in records:
        key = row["id"]
        if not isinstance(key, str) or not key or key in samples or row.get("task") not in TASKS:
            raise ValueError("样本编号重复、无效或任务类型未知。")
        if (row.get("origin") != "human_reviewed" or not row.get("review_event_id") or not row.get("reviewer_id")
                or not row.get("source_revision_ids") or not row.get("work_ids") or "gold" not in row
                or not row.get("codebook") or row.get("export_authorized") is not True
                or row.get("private_material") is not False):
            raise ValueError("真实样本须有授权、人审、来源、版本和非私人材料依据。")
        node = "sample:" + key
        root(node)
        for field in ("work_ids", "translation_groups", "duplicate_groups"):
            values = row.get(field, [])
            if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
                raise ValueError("作品及译本/近重复分组须为稳定标识数组。")
            for value in values:
                join(node, field + ":" + value)
        samples[key] = row
    components = defaultdict(list)
    for key in samples:
        components[root("sample:" + key)].append(key)
    groups = []
    for keys in sorted(components.values(), key=lambda value: sorted(value)):
        keys = sorted(keys)
        identity = digest(keys)
        # Existing sealed assignments must agree across the complete connected
        # component. A cross-book task can never straddle development/heldout.
        assigned = {samples[k]["split"] for k in keys if samples[k].get("split")}
        if assigned - {"development", "heldout"} or len(assigned) > 1:
            raise ValueError("同一作品/译本/近重复连通组跨越开发与封存集。")
        split = next(iter(assigned)) if assigned else ("heldout" if int(digest([salt, identity])[:8], 16) % 5 == 0 else "development")
        groups.append({"id": identity, "sample_ids": keys, "split": split})
    return {"version": VERSION, "status": "ready" if records else "no_human_gold",
        "dataset_hash": digest(records), "split_salt": salt, "groups": groups,
        "samples": {key: {"hash": digest(row), "task": row["task"], "source_revision_ids": row["source_revision_ids"],
                          "codebook": row["codebook"]} for key, row in samples.items()}}


def evaluate(records, predictions, manifest, *, split):
    if manifest.get("version") != VERSION or manifest.get("dataset_hash") != digest(records):
        raise ValueError("金标准或版本已变化，不能复用封存切分。")
    wanted = {key for group in manifest["groups"] if group["split"] == split for key in group["sample_ids"]}
    expected = {row["id"]: row for row in records if row["id"] in wanted}
    actual = {}
    for row in predictions:
        if row.get("id") not in expected or row["id"] in actual:
            raise ValueError("输出重复或混入本次切分外样本。")
        if row.get("origin") != "model_run" or not all(row.get(k) for k in ("run_id", "model_artifact", "prompt_version", "codebook", "environment")):
            raise ValueError("输出必须来自有真实执行身份的模型运行。")
        actual[row["id"]] = row
    counts, errors, latencies = defaultdict(Counter), [], defaultdict(list)
    for key, gold in expected.items():
        counter = counts[gold["task"]]
        counter["total"] += 1
        row = actual.get(key)
        if row is None:
            counter["missing"] += 1
            errors.append({"id": key, "type": "missing_output"})
            continue
        if row["codebook"] != gold["codebook"] or row.get("source_revision_ids") != gold["source_revision_ids"]:
            raise ValueError("模型结果的编码手册或来源版本与样本不符。")
        for stage, elapsed in row.get("latency_ms", {}).items():
            if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) and elapsed >= 0:
                latencies[stage].append(elapsed)
        if row.get("format_valid") is not True:
            counter["format_failure"] += 1
            errors.append({"id": key, "type": "format_failure"})
            continue
        counter["format_valid"] += 1
        if row.get("schema_valid") is not True or row.get("spans_valid") is not True:
            counter["source_or_schema_failure"] += 1
            errors.append({"id": key, "type": "source_or_schema_failure"})
            continue
        counter["source_schema_valid"] += 1
        if row.get("rejected") is True:
            if not row.get("rejection_reason"):
                raise ValueError("拒判须有具体原因。")
            counter["rejected"] += 1
            continue
        counter["retained"] += 1
        if gold["task"] == "retrieval":
            relevant = set(gold["gold"])
            ranked = list(dict.fromkeys(row.get("prediction", [])))[:20]
            counter["relevant_total"] += len(relevant)
            counter["relevant_retrieved"] += len(relevant & set(ranked))
            counter["reciprocal_rank_sum"] += next((1/(i+1) for i, value in enumerate(ranked) if value in relevant), 0)
            correct = bool(relevant & set(ranked))
        else:
            # Exact categorical labels only. Open-ended interpretation quality
            # needs an independent human-coded outcome, not string similarity.
            correct = row.get("prediction") == gold["gold"]
        counter["correct" if correct else "incorrect"] += 1
        if not correct:
            errors.append({"id": key, "type": gold["task"] + "_error"})
        # Citation support is a separate human judgment, never inferred from
        # schema/offset validity or an answer supplied by the generation model.
        support = row.get("citation_assessment", {})
        if support.get("origin") == "human_reviewed" and support.get("reviewer_id") and support.get("event_id"):
            counter["citation_assessed"] += 1
            counter["citation_supported"] += support.get("supported") is True
    results = {}
    for task, counter in counts.items():
        results[task] = {**dict(counter), "retained_coverage": counter["retained"]/counter["total"],
            "retained_error_rate": counter["incorrect"]/counter["retained"] if counter["retained"] else None,
            "format_success_rate": counter["format_valid"]/counter["total"],
            "citation_support_rate": counter["citation_supported"]/counter["citation_assessed"] if counter["citation_assessed"] else None}
        if task == "retrieval":
            results[task].update(recall_at_20=counter["relevant_retrieved"]/counter["relevant_total"] if counter["relevant_total"] else None,
                mrr_at_20=counter["reciprocal_rank_sum"]/counter["retained"] if counter["retained"] else None)
    return {"version": VERSION, "split": split, "dataset_hash": manifest["dataset_hash"],
        "status": "measured" if expected else "no_human_gold", "sample_count": len(expected), "tasks": results,
        "errors": errors, "latency_ms": {stage: {"n": len(values), "p50": sorted(values)[(len(values)-1)//2],
            "p95": sorted(values)[min(len(values)-1, int(len(values)*.95))]} for stage, values in latencies.items()},
        "training_started": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["split", "score"])
    parser.add_argument("--gold", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--salt", default="stl-20261117-v1")
    parser.add_argument("--predictions")
    parser.add_argument("--split", choices=["development", "heldout"], default="development")
    parser.add_argument("--output")
    args = parser.parse_args()
    records = read_jsonl(args.gold)
    if args.mode == "split":
        report = grouped_manifest(records, salt=args.salt)
        # Sealed assignment is immutable; explicit new filename for a new set.
        with Path(args.manifest).open("x", encoding="utf-8") as target:
            json.dump(report, target, ensure_ascii=False, indent=2)
    else:
        if not args.predictions or not args.output:
            parser.error("score requires --predictions and --output")
        report = evaluate(records, read_jsonl(args.predictions), json.loads(Path(args.manifest).read_text()), split=args.split)
        with Path(args.output).open("x", encoding="utf-8") as target:
            json.dump(report, target, ensure_ascii=False, indent=2)
    print(json.dumps({k: report[k] for k in ("version", "status")}, ensure_ascii=False))


if __name__ == "__main__":
    main()

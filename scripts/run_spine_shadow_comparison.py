#!/usr/bin/env python3
"""Run a bounded, read-only flat-vs-spine Meilisearch shadow comparison."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import urllib.error
import urllib.request


BOOKS = {
    "世界的苦难": "1fcff5d5-356e-4571-acde-5b057fbf2c0e",
    "国家的视角": "16d49f43-81e9-4a01-8eff-74940f9946b8",
}

QUERIES = [
    {"id": "local_fact", "book": "国家的视角", "query": "国家制定分类和地籍图册的目的"},
    {"id": "whole_book_theme", "book": "国家的视角", "query": "国家如何通过分类和制度塑造社会"},
    {"id": "argument_progression", "book": "国家的视角", "query": "高现代主义与国家能力"},
    {"id": "condition_counterexample", "book": "国家的视角", "query": "国家简化地图失败的条件和地方知识"},
    {"id": "local_fact", "book": "世界的苦难", "query": "贫困与社会结构中的支配关系"},
    {"id": "whole_book_theme", "book": "世界的苦难", "query": "社会结构如何影响个人生活机会"},
    {"id": "argument_progression", "book": "世界的苦难", "query": "象征暴力与社会再生产"},
    {"id": "condition_counterexample", "book": "世界的苦难", "query": "社会科学调查中的例外和限制条件"},
    {"id": "cross_document", "books": ["国家的视角", "世界的苦难"], "query": "国家能力与地方知识如何发生张力"},
    {"id": "cross_document", "books": ["国家的视角", "世界的苦难"], "query": "制度分类与社会不平等的关系"},
]


def _request(base_url, key, path, payload=None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(base_url.rstrip("/") + path, data=data, method="POST" if payload is not None else "GET")
    request.add_header("Authorization", f"Bearer {key}")
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
        return getattr(exc, "code", 0) or 0, {"error": type(exc).__name__, "message": str(exc)}


def _filter(field, ids):
    return "(" + " OR ".join(f'{field} = "{value}"' for value in ids) + ")"


def _stable_hit(hit, *, spine=False):
    text = hit.get("body_text") if spine else hit.get("text")
    spine_metadata = hit.get("spine") if isinstance(hit.get("spine"), dict) else {}
    return {
        "id": hit.get("id"),
        "title": hit.get("title"),
        "edition_id": hit.get("edition_id") if not spine else hit.get("source_id"),
        "source_revision": hit.get("source_revision"),
        "scope_token": hit.get("scope_token"),
        "text": re.sub(r"\s+", " ", str(text or "")).strip()[:360],
        "context": re.sub(r"\s+", " ", str(hit.get("context_text") or "")).strip()[:240],
        "has_direct_spine_fields": bool(spine_metadata) or any(key in hit for key in ("structure_id", "node_id", "chapter_path")),
    }


def _query(base_url, key, index, query, filter_value, *, spine):
    status, result = _request(base_url, key, f"/indexes/{index}/search", {
        "q": query,
        "limit": 10,
        "filter": filter_value,
        "attributesToRetrieve": [
            "id", "title", "text", "body_text", "context_text", "edition_id", "source_id",
            "source_revision", "source_type", "scope_token", "catalog_revision_id", "page_index",
            "printed_label", "passage_id", "structure_id", "node_id", "chapter_path", "spine",
        ],
    })
    if status != 200:
        return {"status": status, "error": result}
    hits = result.get("hits", [])
    return {
        "status": status,
        "estimated_total": result.get("estimatedTotalHits"),
        "hits": [_stable_hit(hit, spine=spine) for hit in hits],
    }


def _overlap(left, right):
    left_ids = {row.get("id") for row in left.get("hits", []) if row.get("id")}
    right_ids = {row.get("id") for row in right.get("hits", []) if row.get("id")}
    left_text = {row.get("text") for row in left.get("hits", []) if row.get("text")}
    right_text = {row.get("text") for row in right.get("hits", []) if row.get("text")}
    return {
        "id_overlap_at_10": len(left_ids & right_ids),
        "evidence_text_overlap_at_10": len(left_text & right_text),
        "flat_hits": len(left_ids),
        "spine_hits": len(right_ids),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--flat-index", required=True)
    parser.add_argument("--spine-index", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    flat_status, flat_stats = _request(args.url, args.key, f"/indexes/{args.flat_index}/stats")
    spine_status, spine_stats = _request(args.url, args.key, f"/indexes/{args.spine_index}/stats")
    results = []
    for item in QUERIES:
        names = item.get("books") or [item["book"]]
        ids = [BOOKS[name] for name in names]
        flat_filter = _filter("edition_id", ids)
        spine_filter = _filter("source_id", ids) + ' AND source_type = "edition"'
        flat = _query(args.url, args.key, args.flat_index, item["query"], flat_filter, spine=False)
        spine = _query(args.url, args.key, args.spine_index, item["query"], spine_filter, spine=True)
        results.append({
            "id": item["id"], "query": item["query"], "books": names,
            "flat": flat, "spine": spine, "comparison": _overlap(flat, spine),
        })

    payload = {
        "schema": "stl.spine_shadow_comparison.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "indices": {
            "flat": {"uid": args.flat_index, "http_status": flat_status, "stats": flat_stats},
            "spine": {"uid": args.spine_index, "http_status": spine_status, "stats": spine_stats},
        },
        "queries": results,
        "acceptance": {
            "all_requests_ok": all(row["flat"].get("status") == 200 and row["spine"].get("status") == 200 for row in results),
            "spine_hits_have_source_identity": all(
                all(hit.get("edition_id") and hit.get("source_revision") for hit in row["spine"].get("hits", []))
                for row in results
            ),
            "spine_direct_tree_fields_in_index": any(
                hit.get("has_direct_spine_fields") for row in results for hit in row["spine"].get("hits", [])
            ),
            "note": "前端显示所需节点路径仍由 Django 按 source_revision 回填，本报告只观察索引返回。",
        },
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "queries": len(results),
        "all_requests_ok": payload["acceptance"]["all_requests_ok"],
        "flat_documents": flat_stats.get("numberOfDocuments"),
        "spine_documents": spine_stats.get("numberOfDocuments"),
        "spine_direct_tree_fields_in_index": payload["acceptance"]["spine_direct_tree_fields_in_index"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

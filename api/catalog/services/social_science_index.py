"""Candidate-only orchestration for the full social-science discovery index."""

from __future__ import annotations

from catalog.services.social_science_corpus import corpus_admission_plan


def full_corpus_index_plan(*, limit=0):
    rows = corpus_admission_plan(limit=limit)
    blockers = [
        {"edition_id": row["edition_id"], "title": row["title"], "reasons": row["blockers"]}
        for row in rows
        if not row["admissible"]
    ]
    warnings = [
        {"edition_id": row["edition_id"], "title": row["title"], "warnings": row["warnings"]}
        for row in rows
        if row.get("warnings")
    ]
    return {
        "schema": "stl.social_science_full_index_plan.v1",
        "scope": "published_active_editions",
        "edition_count": len(rows),
        "admissible_count": sum(row["admissible"] for row in rows),
        "blocker_count": len(blockers),
        "blockers": blockers,
        "warning_count": len(warnings),
        "warnings": warnings,
        "activation": "never during build",
        "rows": rows,
    }


def request_full_corpus_index(actor=None, *, limit=0):
    from rest_framework.exceptions import ValidationError
    from catalog.services.discovery_indexing import request_rebuild

    if limit != 0:
        raise ValidationError({"limit": "--limit 仅用于预览。执行全馆重建前必须检查全部版本。"})
    report = full_corpus_index_plan()
    if report["blockers"]:
        raise ValidationError({"corpus": "全量索引前必须完成每个版本的准入和结构核对。", "blockers": report["blockers"]})
    job = request_rebuild(actor, activate=False)
    return {**report, "scheduled": True, "job_id": str(job.pk), "job_status": job.status}

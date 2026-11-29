"""Whole-book compilation entry point over the existing provider pipeline."""

from __future__ import annotations

from catalog.services.social_science_corpus import admit_corpus_sources, corpus_admission_plan


def whole_book_compilation_plan(*, limit=0):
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
        "schema": "stl.social_science_whole_book_compilation.v1",
        "scope": "whole",
        "execution": "existing_provider_celery_pipeline",
        "edition_count": len(rows),
        "admissible_count": sum(row["admissible"] for row in rows),
        "blocker_count": len(blockers),
        "blockers": blockers,
        "warning_count": len(warnings),
        "warnings": warnings,
        "rows": rows,
    }


def schedule_whole_book_compilation(actor, *, profile_key, execution_mode="provider", limit=0):
    from rest_framework.exceptions import ValidationError

    if execution_mode != "provider":
        raise ValidationError("本轮社科整书编纂只允许已配置的 provider；Hermes/agent 由另一对话负责。")
    report = whole_book_compilation_plan(limit=limit)
    if report["blockers"]:
        raise ValidationError({"corpus": "整书编纂前必须完成每个版本的准入和结构核对。", "blockers": report["blockers"]})
    rows = admit_corpus_sources(
        actor,
        profile_key=profile_key,
        execution_mode=execution_mode,
        limit=limit,
    )
    return {**report, "scheduled": sum(row.get("scheduled", False) for row in rows), "rows": rows}

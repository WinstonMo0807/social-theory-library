"""Import the sealed social-science question fixture into the candidate DB."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from django.contrib.auth import get_user_model
from django.db import transaction

from catalog import models as m


SCHEMA = "stl.social_science_evaluation_set_import.v1"
DEFAULT_COUNT = 20


def _read_questions(path: str | Path, *, count: int) -> tuple[list[dict], str]:
    source = Path(path).expanduser().resolve()
    raw = source.read_bytes()
    rows = []
    for line_number, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"第{line_number}行不是合法JSON。") from exc
        if not isinstance(row, dict) or not row.get("id") or not row.get("question"):
            raise ValueError(f"第{line_number}行缺少稳定id或question。")
        rows.append(row)
        if len(rows) == count:
            break
    if len(rows) != count:
        raise ValueError(f"题目数量为{len(rows)}，无法满足要求的{count}题。")
    return rows, hashlib.sha256(raw).hexdigest()


def evaluation_set_import_plan(*, source: str | Path, name: str, count: int = DEFAULT_COUNT) -> dict:
    rows, source_sha256 = _read_questions(source, count=count)
    existing = m.SearchEvaluationSet.objects.filter(name=name).first()
    return {
        "schema": SCHEMA,
        "name": name,
        "source": str(Path(source).expanduser().resolve()),
        "source_sha256": source_sha256,
        "question_count": len(rows),
        "fixture_ids": [row["id"] for row in rows],
        "existing_set_id": str(existing.pk) if existing else None,
        "write_scope": "candidate_database_only",
        "gold_created": False,
    }


@transaction.atomic
def import_evaluation_set(*, source: str | Path, name: str, actor_id, count: int = DEFAULT_COUNT) -> dict:
    rows, source_sha256 = _read_questions(source, count=count)
    actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first()
    if actor is None:
        raise ValueError("评测集创建账户不存在或未启用。")
    metadata = {
        "schema": SCHEMA,
        "source_path": str(Path(source).expanduser().resolve()),
        "source_sha256": source_sha256,
        "fixture_ids": [row["id"] for row in rows],
        "question_count": len(rows),
        "gold_status": "human_review_required",
        "machine_labels_are_not_gold": True,
    }
    dataset, _ = m.SearchEvaluationSet.objects.update_or_create(
        name=name,
        defaults={
            "description": "社科特化检索与证据归因双评审集。题目来自项目固定题库。",
            "language": "zh/en",
            "is_active": True,
            "metadata": metadata,
            "created_by": actor,
        },
    )
    dataset.queries.all().delete()
    for order, row in enumerate(rows, 1):
        notes = {
            "fixture_id": row["id"],
            "version": row.get("version"),
            "split": row.get("split"),
            "task_type": row.get("task_type"),
            "tags": row.get("tags", []),
            "discipline": row.get("discipline", []),
            "rubric": row.get("rubric", {}),
            "acceptable_interpretations": row.get("acceptable_interpretations", []),
            "source_refs": row.get("sources", []),
        }
        m.SearchEvaluationQuery.objects.create(
            evaluation_set=dataset,
            query_text=str(row["question"]).strip(),
            filters={},
            order=order,
            notes=json.dumps(notes, ensure_ascii=False, sort_keys=True),
        )
    return {
        **evaluation_set_import_plan(source=source, name=name, count=count),
        "evaluation_set_id": str(dataset.pk),
        "imported": len(rows),
    }

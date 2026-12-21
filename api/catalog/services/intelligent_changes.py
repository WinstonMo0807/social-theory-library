"""Only reversible, version-bound corrections to unpublished edition fields."""

from uuid import uuid4

from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError, PermissionDenied

from catalog.models import Edition, Work
from .field_locks import state
from .intelligent_review import Changed
from .intelligent_frame import edition_warning
from .intelligent_batch import require_current
from .work_editor import WorkflowEditConflict, WorkflowEditError
from .workspace_edits import save_workspace_edits, workspace_edit_version

FIELDS = {"version_label": "版次", "publication_place": "出版地", "series": "丛书"}


def inspect(actor, work_id, edition_id, version, field):
    work = get_object_or_404(Work.objects.select_for_update(), pk=work_id)
    edition = get_object_or_404(Edition.objects.select_for_update(), pk=edition_id, work=work)
    edition.work = work
    if (
        edition.state != "draft"
        or edition.active_catalog_revision_id
        or work.editions.filter(state="published").exists()
    ):
        raise PermissionDenied("只允许在未公开的书目草稿上操作。")
    if workspace_edit_version(edition) != version:
        raise Changed()
    row = next((r for r in state(edition, actor) if r["name"] == field), None)
    protected = edition.field_decisions.filter(
        field_name=field, status__in=["confirmed", "conflict", "not_applicable"]
    )
    if (
        field not in FIELDS
        or not row
        or row["scope"] != "edition"
        or not row["can_edit"]
        or row["locks"]
        or protected.exists()
        or row["value"] != getattr(edition, field, None)
    ):
        raise PermissionDenied("此栏已核定、有锁或不适合批量修改。")
    return edition, row["value"]


def validate(field, value):
    from catalog.workflow_views import SECTION_SERIALIZERS

    section = SECTION_SERIALIZERS["bibliography"](data={field: value}, partial=True)
    section.is_valid(raise_exception=True)
    if set(section.validated_data) != {field} or section.validated_data[field] != value:
        raise ValidationError("请在书目页核对原值和格式。")
    return {"bibliography": section.validated_data}


def propose(actor, records, edits):
    result = []
    if len({row["edition_id"] for row in edits}) != len(edits):
        raise ValidationError("每个版本一次只核对一处修改。")
    for row in sorted(edits, key=lambda r: (str(r["work_id"]), str(r["edition_id"]))):
        item = next(
            (
                r
                for r in records
                if r["kind"] == "work"
                and r.get("edition_id") == str(row["edition_id"])
                and r["id"] == str(row["work_id"])
            ),
            None,
        )
        if not item or item["version"] != row["version"]:
            raise Changed()
        field, new = row["field"], row["value"]
        edition, old = inspect(actor, item["id"], item["edition_id"], item["version"], field)
        require_current(item, edition)
        if field == "version_label" and (warning := edition_warning(new)):
            raise ValidationError(warning)
        if old == new or not isinstance(old, str):
            raise ValidationError("本次没有可逆的变更。")
        validate(field, old)
        validate(field, new)
        result.append(
            {
                "id": item["id"],
                "edition_id": item["edition_id"],
                "title": edition.work.title,
                "field": field,
                "label": FIELDS[field],
                "before": old,
                "after": new,
                "version": item["version"],
            }
        )
    return result


def apply(actor, records, rows, undo=False):
    # Caller holds an owner lock and wraps ALL rows and the receipt in one transaction.
    for row in rows:
        field = row["field"]
        edition, actual = inspect(actor, row["id"], row["edition_id"], row["version"], field)
        record = next(r for r in records if r.get("edition_id") == row["edition_id"])
        if not undo:
            require_current(record, edition)
        if actual != row["after" if undo else "before"]:
            raise Changed()
        target = row["before" if undo else "after"]
        try:
            _, receipt, _ = save_workspace_edits(
                actor=actor,
                work_id=edition.work_id,
                edition_id=edition.pk,
                expected_version=row["version"],
                request_id=str(uuid4()),
                sections=validate(field, target),
                confirmations=[],
                suggestions=[],
            )
        except WorkflowEditConflict as exc:
            raise Changed() from exc
        except WorkflowEditError as exc:
            raise ValidationError(str(exc)) from exc
        edition = Edition.objects.select_related("work").get(pk=edition.pk)
        if getattr(edition, field) != target:
            raise Changed("回读不一致，整批未写入。")
        row["version"] = workspace_edit_version(edition)
        row["receipt"] = str(receipt.pk)
        record["version"] = row["version"]


def verify(rows, undo):
    for row in rows:
        edition = get_object_or_404(
            Edition.objects.select_related("work"), pk=row["edition_id"], work_id=row["id"]
        )
        if (
            workspace_edit_version(edition) != row["version"]
            or getattr(edition, row["field"]) != row["before" if undo else "after"]
        ):
            raise Changed()

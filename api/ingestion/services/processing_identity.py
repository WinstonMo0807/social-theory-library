"""Live catalogue labels for task displays; never persist a second book title."""
from collections import defaultdict
from uuid import UUID

from catalog.models import Edition, EditorialRevision, KnowledgeNode, ReadingPath, RecommendationIssue, ScholarProfile, Work


def _record_target(job):
    stats = getattr(job, "stats", None) or {}
    kind = getattr(job, "job_type", "")
    if kind == "projection_refresh":
        target, identifier = stats.get("target_type"), stats.get("target_id")
    elif kind == "discovery_index" and stats.get("action") == "source":
        target, identifier = stats.get("source_type"), stats.get("source_id")
    else:
        return None
    try:
        return str(target), str(UUID(str(identifier)))
    except ValueError:
        return None


def _issue_id(job):
    stats = job.stats if isinstance(job.stats, dict) else {}
    try:
        return str(UUID(str(stats.get("issue_id", ""))))
    except ValueError:
        return ""


def processing_edition(job):
    asset = job.asset if job.asset_id else None
    edition = asset.edition if asset else getattr(job, "edition", None)
    upload = getattr(job, "upload_item", None)
    if edition is None and upload is not None and upload.edition_id:
        edition = upload.edition
    return edition


def edition_titles(editions):
    titles = {str(edition.work_id): {"title": edition.work.title, "title_has_unpublished_changes": False} for edition in editions}
    seen = set()
    for revision in EditorialRevision.objects.filter(target_type="work", status="draft", target_id__in=list(titles)).order_by("target_id", "-revision"):
        work_id = str(revision.target_id)
        if work_id in seen:
            continue
        seen.add(work_id)
        title = (revision.materialized_preview or {}).get("title")
        if isinstance(title, str) and title.strip():
            titles[work_id] = {"title": title, "title_has_unpublished_changes": title != titles[work_id]["title"]}
    return titles


def task_titles(jobs):
    titles = edition_titles([edition for job in jobs if (edition := processing_edition(job)) is not None])
    targets = defaultdict(set)
    for job in jobs:
        target = _record_target(job)
        if target and not processing_edition(job):
            targets[target[0]].add(target[1])
    editions = list(Edition.objects.filter(pk__in=targets["edition"]).select_related("work"))
    labels = edition_titles(editions)
    for edition in editions:
        titles[("edition", str(edition.pk))] = {"edition": edition, **labels[str(edition.work_id)]}
    for kind, model, field in (
        ("work", Work, "title"), ("scholar", ScholarProfile, "person__preferred_name"),
        ("node", KnowledgeNode, "canonical_name_zh"), ("reading_path", ReadingPath, "title"),
        ("recommendation_issue", RecommendationIssue, "title"),
    ):
        for key, title in model.objects.filter(pk__in=targets[kind]).values_list("pk", field):
            titles[(kind, str(key))] = {"title": title}
    issue_ids = {_issue_id(job) for job in jobs if getattr(job, "job_type", "") == "editorial_assistance"} - {""}
    titles.update({f"issue:{issue.pk}": {"title": issue.title} for issue in RecommendationIssue.objects.filter(pk__in=issue_ids)})
    return titles


def draft_title_work_ids(query):
    return EditorialRevision.objects.filter(
        target_type="work", status="draft", materialized_preview__title__icontains=query,
    ).order_by().values_list("target_id", flat=True)


def concept_review_url(job):
    if not job.asset_id:
        return ""
    return (f"/admin/theories/relations?review_work={job.asset.edition.work_id}&review_file={job.asset_id}"
            f"&review_status=all&processing_task={job.pk}")


def processing_identity(job, titles=None):
    if getattr(job, "job_type", "") == "editorial_assistance":
        issue_id = _issue_id(job)
        title = (titles if titles is not None else task_titles([job])).get(f"issue:{issue_id}", {}).get("title", "已移除的特别策划" if issue_id else "特别策划来源待核对")
        return {"title": title, "title_has_unpublished_changes": False, "edition_label": "特别策划候选",
                "edition_id": None, "work_id": None, "source_filename": "",
                "workbench_url": f"/admin/recommendations/issues/{issue_id}?assistant={job.pk}" if issue_id else ""}
    edition = processing_edition(job)
    target = _record_target(job)
    target_info = {}
    if target and edition is None:
        target_info = (titles if titles is not None else task_titles([job])).get(target, {})
        edition = target_info.get("edition")
    upload = getattr(job, "upload_item", None)
    filename = upload.source_filename if upload else job.asset.original_filename if job.asset_id else ""
    fallback = job.get_job_type_display() if hasattr(job, "get_job_type_display") else "语义索引任务"
    if target and target[0] == "evidence_curation":
        fallback = f"原文策展材料 · {target[1][:8]}"
    elif target:
        fallback = f"{fallback} · 目标 {target[1][:8]}"
    version = " · ".join(str(part) for part in (
        edition.version_label, edition.publication_year, edition.publisher,
    ) if part) if edition else ""
    return {
        "title": target_info.get("title") or (edition.work.title if edition else filename or fallback),
        "title_has_unpublished_changes": target_info.get("title_has_unpublished_changes", False),
        **((titles or {}).get(str(edition.work_id), {}) if edition else {}),
        "edition_label": version or ("出版信息尚未填写" if edition else ""),
        "edition_id": str(edition.pk) if edition else None,
        "work_id": str(edition.work_id) if edition else target[1] if target and target[0] == "work" and target_info else None,
        "source_filename": filename,
        "workbench_url": (
            f"/admin/library/works/{edition.work_id}?edition={edition.pk}#file" if edition
            else f"/admin/library/works/{target[1]}" if target and target[0] == "work" and target_info
            else f"/admin/intake/{upload.pk}#file" if upload else ""
        ),
    }

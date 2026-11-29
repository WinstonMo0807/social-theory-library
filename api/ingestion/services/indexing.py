import time

import httpx
from django.conf import settings

from catalog.models import Asset
from catalog.services.publication_eligibility import public_taxonomy_snapshot


def _headers():
    if not settings.MEILISEARCH_MASTER_KEY:
        return {}
    return {"Authorization": f"Bearer {settings.MEILISEARCH_MASTER_KEY}"}


def _wait_task(task_payload: dict, timeout: float = 45) -> dict:
    task_uid = task_payload.get("taskUid")
    if task_uid is None:
        return task_payload
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            response = httpx.get(
                f"{settings.MEILISEARCH_URL.rstrip('/')}/tasks/{task_uid}",
                headers=_headers(),
                timeout=min(5, max(0.001, deadline - time.monotonic())),
            )
            response.raise_for_status()
        except (httpx.ReadTimeout, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code != 408:
                raise
            # The accepted task can still be running during a slow status read.
            # Poll that same task within the original deadline; do not resubmit.
            time.sleep(min(1, max(0, deadline - time.monotonic())))
            continue
        payload = response.json()
        if payload.get("status") == "succeeded":
            return payload
        if payload.get("status") in {"failed", "canceled"}:
            error = payload.get("error", {})
            raise RuntimeError(error.get("message") or f"Meilisearch 任务 {task_uid} 失败。")
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise TimeoutError(f"等待 Meilisearch 任务 {task_uid} 超时。")


def ensure_passage_index() -> None:
    base_url = settings.MEILISEARCH_URL.rstrip("/")
    response = httpx.get(
        f"{base_url}/indexes/passages",
        headers=_headers(),
        timeout=5,
    )
    if response.status_code == 404:
        created = httpx.post(
            f"{base_url}/indexes",
            headers=_headers(),
            json={"uid": "passages", "primaryKey": "id"},
            timeout=5,
        )
        created.raise_for_status()
        _wait_task(created.json())
    else:
        response.raise_for_status()

    settings_response = httpx.get(
        f"{base_url}/indexes/passages/settings",
        headers=_headers(),
        timeout=5,
    )
    settings_response.raise_for_status()
    current = settings_response.json()
    desired_searchable = ["title", "authors", "text"]
    desired_filterable = [
        "asset_id",
        "edition_id",
        "work_id",
        "document_type",
        "language",
        "publication_year",
        "theory_slugs",
        "topic_slugs",
        "is_public",
        "catalog_revision_id",
    ]
    if (
        current.get("searchableAttributes") != desired_searchable
        or current.get("filterableAttributes") != desired_filterable
        or not {"passage_id", "catalog_revision_id"}.issubset(set(current.get("displayedAttributes") or []))
        and "*" not in (current.get("displayedAttributes") or [])
    ):
        updated = httpx.patch(
            f"{base_url}/indexes/passages/settings",
            headers=_headers(),
            json={
                "searchableAttributes": desired_searchable,
                "filterableAttributes": desired_filterable,
                "displayedAttributes": [
                    "id",
                    "passage_id",
                    "catalog_revision_id",
                    "asset_id",
                    "edition_id",
                    "edition_slug",
                    "work_id",
                    "title",
                    "authors",
                    "document_type",
                    "language",
                    "publication_year",
                    "theory_slugs",
                    "theory_names",
                    "topic_slugs",
                    "topic_names",
                    "page_index",
                    "printed_label",
                    "text",
                    "bbox",
                    "is_public",
                ],
                "searchCutoffMs": 1200,
            },
            timeout=5,
        )
        updated.raise_for_status()
        _wait_task(updated.json())


def _indexed_asset_document_ids(asset_id: str, *, catalog_revision_id: str = "") -> set[str]:
    base_url = settings.MEILISEARCH_URL.rstrip("/")
    document_ids: set[str] = set()
    offset = 0
    limit = 1000
    while True:
        response = httpx.post(
            f"{base_url}/indexes/passages/documents/fetch",
            headers=_headers(),
            json={
                "filter": f'asset_id = "{asset_id}"' + (f' AND catalog_revision_id = "{catalog_revision_id}"' if catalog_revision_id else ''),
                "offset": offset,
                "limit": limit,
                "fields": ["id"],
            },
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("results") or []
        document_ids.update(str(item["id"]) for item in results if item.get("id"))
        total = int(payload.get("total") or len(document_ids))
        if offset + len(results) >= total:
            return document_ids
        if not results:
            raise RuntimeError("Meilisearch 文档分页提前结束。")
        offset += len(results)


def _remove_stale_asset_documents(asset_id: str, current_ids: set[str], *, catalog_revision_id: str = "") -> int:
    stale_ids = sorted(_indexed_asset_document_ids(asset_id, catalog_revision_id=catalog_revision_id) - current_ids)
    chunk_size = 1000
    for offset in range(0, len(stale_ids), chunk_size):
        response = httpx.post(
            f"{settings.MEILISEARCH_URL.rstrip('/')}/indexes/passages/documents/delete-batch",
            headers=_headers(),
            json=stale_ids[offset : offset + chunk_size],
            timeout=30,
        )
        response.raise_for_status()
        _wait_task(response.json(), timeout=60)
    return len(stale_ids)


def _passage_payload_is_current(asset_id, revision_id, passages):
    """A completed write may outlive the worker's polling deadline."""
    remaining = {row["id"]: row for row in passages}
    total = len(passages)
    if len(remaining) != total or not total:
        return False
    offset = 0
    while remaining:
        response = httpx.post(
            f"{settings.MEILISEARCH_URL.rstrip('/')}/indexes/passages/documents/fetch",
            headers=_headers(),
            json={
                "filter": f'asset_id = "{asset_id}" AND catalog_revision_id = "{revision_id}"',
                "offset": offset, "limit": 128,
            },
            timeout=30,
        )
        response.raise_for_status()
        body = response.json()
        rows = body.get("results")
        if body.get("total") != total or not rows:
            return False
        for row in rows:
            expected = remaining.pop(row["id"], None)
            if expected is None or row != expected:
                return False
        offset += len(rows)
    return offset == total


def index_asset(asset: Asset, *, is_public: bool | None = None, catalog_revision=None,
                verify_existing: bool = False) -> dict:
    if is_public is False:
        return {"backend": "staging-only", "documents": 0, "reason": "awaiting_formal_fulltext_publication"}
    work = asset.edition.work
    revision = catalog_revision or asset.edition.active_catalog_revision
    eligible_revision = bool(
        revision and revision.reader_asset_id == asset.pk
        and revision.edition_id == asset.edition_id
        and revision.metadata_ready
        and revision.status in {"active", "preparing"}
        and asset.edition.state == "published"
        and (revision.fulltext_ready or (revision.provenance or {}).get("requested_fulltext_ready"))
    )
    if not eligible_revision:
        # Do not overwrite an active namespace from an extraction/manual path.
        return {"backend": "staging-only", "documents": 0, "reason": "awaiting_formal_fulltext_publication"}
    is_public = eligible_revision and is_public is not False
    revision_id = str(revision.pk)
    snapshot = public_taxonomy_snapshot(dict(revision.snapshot or {}))
    work_snapshot = snapshot.get("work") or {}
    edition_snapshot = snapshot.get("edition") or {}
    authors = list(
        asset.edition.contributions.filter(approved=True)
        .order_by("order")
        .values_list("person__preferred_name", flat=True)
    )
    approved_relations = work.knowledge_relations.filter(approved=True).select_related(
        "theory_school",
        "topic",
    )
    theories = [
        relation.theory_school
        for relation in approved_relations
        if relation.theory_school_id
    ]
    topics = [
        relation.topic
        for relation in approved_relations
        if relation.topic_id
    ]
    authors = [row.get("name", "") for row in snapshot.get("contributions", [])]
    knowledge = snapshot.get("knowledge") or {}
    theory_rows = knowledge.get("nodes") or []
    topic_rows = knowledge.get("topics") or []
    passages = [
        {
            "id": f"{revision_id}_{passage.id}",
            "passage_id": str(passage.id),
            "catalog_revision_id": revision_id,
            "asset_id": str(asset.id),
            "edition_id": str(asset.edition_id),
            "edition_slug": edition_snapshot.get("public_slug", ""),
            "work_id": str(work.id),
            "title": work_snapshot.get("title", ""),
            "authors": authors,
            "document_type": work_snapshot.get("document_type", ""),
            "language": work_snapshot.get("language", ""),
            "publication_year": edition_snapshot.get("publication_year"),
            "theory_slugs": [row.get("slug", "") for row in theory_rows],
            "theory_names": [row.get("name", "") for row in theory_rows],
            "topic_slugs": [row.get("slug", "") for row in topic_rows],
            "topic_names": [row.get("name", "") for row in topic_rows],
            "page_index": passage.page.index,
            "printed_label": passage.page.printed_label,
            "text": passage.text,
            "bbox": passage.bbox_union,
            "is_public": is_public,
        }
        for passage in asset.pages.prefetch_related("passages").all()
        for passage in passage.passages.all()
    ]
    try:
        ensure_passage_index()
        if not passages:
            removed = _remove_stale_asset_documents(str(asset.id), set(), catalog_revision_id=revision_id)
            return {
                "backend": "no-passages",
                "documents": 0,
                "removed_stale_documents": removed,
            }
        if verify_existing and _passage_payload_is_current(str(asset.id), revision_id, passages):
            return {"backend": "meilisearch", "documents": len(passages),
                    "removed_stale_documents": 0, "verified_existing": True}
        response = httpx.post(
            f"{settings.MEILISEARCH_URL.rstrip('/')}/indexes/passages/documents",
            headers=_headers(),
            json=passages,
            timeout=30,
        )
        response.raise_for_status()
        # A complete book can take several minutes on the bounded NAS index.
        # Keep waiting for this accepted task instead of resubmitting the book
        # after the short metadata-operation timeout.
        task = _wait_task(response.json(), timeout=600)
        removed = _remove_stale_asset_documents(
            str(asset.id),
            {passage["id"] for passage in passages},
            catalog_revision_id=revision_id,
        )
        return {
            "backend": "meilisearch",
            "documents": len(passages),
            "removed_stale_documents": removed,
            "task": task,
        }
    except (httpx.HTTPError, RuntimeError, TimeoutError) as exc:
        if settings.REQUIRE_EXTERNAL_SEARCH:
            raise
        return {
            "backend": "database-fallback",
            "documents": len(passages),
            "warning": str(exc),
        }


def remove_asset_from_index(asset: Asset) -> None:
    filter_expression = f'asset_id = "{asset.id}"'
    try:
        response = httpx.post(
            f"{settings.MEILISEARCH_URL.rstrip('/')}/indexes/passages/documents/delete",
            headers=_headers(),
            json={"filter": filter_expression},
            timeout=15,
        )
        response.raise_for_status()
        _wait_task(response.json(), timeout=20)
    except (httpx.HTTPError, RuntimeError, TimeoutError):
        if settings.REQUIRE_EXTERNAL_SEARCH:
            raise

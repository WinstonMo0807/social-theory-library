"""Fresh-read writes for existing non-concurrency API regression scenarios.

Version-conflict/security tests deliberately use APIClient directly, so this
helper cannot auto-repair a stale or absent version in those assertions.
"""
import re
from urllib.parse import urlsplit


def public_topic_curation(slug, name):
    from catalog.models import KnowledgeNode
    concept = KnowledgeNode.objects.create(node_type="concept", slug=slug, canonical_name_zh=name, status="published")
    return {"concept_node_ids": [str(concept.pk)]}


def editorial_request(client, method, path, *args, **kwargs):
    guarded = re.fullmatch(
        r"/api/catalog/admin/(?:scholars|topics|disciplines|subdisciplines|theory-system/(?:nodes|reading-paths))/[^/]+/",
        urlsplit(path).path,
    )
    if guarded and "HTTP_IF_MATCH" not in kwargs:
        current = client.get(path)
        if current.status_code == 200:
            data = current.data if hasattr(current, "data") else current.json()
            kwargs["HTTP_IF_MATCH"] = data["edit_version"]
    return getattr(client, method)(path, *args, **kwargs)

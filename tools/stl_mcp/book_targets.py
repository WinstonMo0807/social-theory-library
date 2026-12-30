"""One book's editorial targets. IDs describe links, never grants of write access."""
from uuid import UUID


def _links(canonical, preview):
    """Group roles by target, keeping both sides of an unapproved replacement."""
    rows = {}
    for source, links in (("canonical", canonical), ("draft", preview)):
        for key, role, status in links:
            if not key:
                continue
            key = str(UUID(str(key)))
            row = rows.setdefault(key, {"source": source})
            if source == "draft":
                row["in_preview"] = True
            if role:
                field = "preview_roles" if source == "draft" else "roles"
                roles = row.setdefault(field, [])
                if role not in roles:
                    roles.append(role)
            if status:
                row.setdefault("link_status", {})[role] = status
    for row in rows.values():
        row.setdefault("in_preview", False)
        if row.get("preview_roles") == row.get("roles"):
            row.pop("preview_roles", None)
        if row["source"] == "draft" and "preview_roles" in row:
            row["roles"] = row.pop("preview_roles")
        if row.get("roles"):
            row["role"] = row["roles"][0]
    return rows


def _knowledge_sources(edition, user):
    from django.db.models import F
    from django.http import Http404
    from rest_framework.exceptions import PermissionDenied
    from catalog.models import DocumentRevision
    from catalog.services.knowledge_sources import require_revision_access

    # Match domain.knowledge_revision, including its source checksum and access checks.
    revisions = DocumentRevision.objects.filter(
        asset__edition=edition, is_active=True, source_checksum=F("asset__sha256"),
        asset__is_current=True, asset__kind="normalized", asset__status="ready",
        asset__validation_status="valid", asset__access_status__in=("public", "registered"),
    ).select_related("asset").order_by("-revision", "pk")
    for revision in revisions:
        try:
            require_revision_access(revision, user, editorial=True)
        except (Http404, PermissionDenied):
            continue
        yield revision


def related_targets(edition, work_row, user) -> dict[str, list[dict]]:
    """Use the server-built, edition-specific work preview, never raw client fields."""
    from django.db.models import Q
    from common.capabilities import Capability, has_capability
    from catalog import models as m
    from catalog.services.curation_projects import visible_issues

    if not has_capability(user, Capability.ACCESS_BACK_OFFICE):
        raise PermissionError("当前账户没有管理权限。")
    if (str(edition.work_id) != str(work_row["id"]) or str(edition.pk) != str(work_row["edition_id"])
            or work_row["type"] != "work"):
        raise ValueError("书目上下文与所选作品、版本不一致。")
    work, data = edition.work, work_row["data"]
    result = {kind: [] for kind in (
        "work", "edition", "scholar_profile", "person", "discipline", "subdiscipline",
        "topic", "knowledge_node", "publisher", "reading_path", "knowledge_relation",
        "timeline_event", "scholar_relation", "evidence_curation", "concept_usage",
        "knowledge_source", "recommendation_issue", "related_work", "media_rendition",
    )}

    def add(group, key, label, *, source="canonical", **fields):
        result[group].append({"id": str(key), "label": " ".join(str(label).split())[:160],
                              "source": source, **fields})

    add("work", work.pk, work.title, edition_id=str(edition.pk))
    others = work.editions.exclude(pk=edition.pk).order_by("-is_primary", "-publication_year", "pk")
    for row in [edition, *others.only("version_label", "publication_year", "publisher", "state", "is_primary")]:
        label = " · ".join(str(v) for v in (row.version_label, row.publisher, row.publication_year) if v)
        add("edition", row.pk, label or "未标版次", selected=row.pk == edition.pk,
            is_primary=row.is_primary, status=row.state)

    # Contributors belong to the selected edition, not all translations of the work.
    credits = _links(
        ((p, role, "approved" if approved else "candidate") for p, role, approved in
         edition.contributions.order_by("order", "pk").values_list("person_id", "role", "approved")),
        ((r.get("person_id"), r.get("role"), None) for r in data["contributors"]["items"]),
    )
    # A reverse FK join alone would include profiles in the recycle bin.
    by_id = {str(key): name for key, name in
             m.Person.objects.filter(pk__in=credits).values_list("pk", "preferred_name")}
    profiles = {str(person): (profile, status) for person, profile, status in
                m.ScholarProfile.objects.filter(person_id__in=credits).values_list("person_id", "pk", "editorial_status")}
    for key, link in credits.items():
        if key not in by_id:
            continue  # A deleted draft reference is not a target.
        if key in profiles:
            profile, status = profiles[key]
            add("scholar_profile", profile, by_id[key], person_id=key, status=status, **link)
        else:
            add("person", key, by_id[key], read_only=True, **link)

    classification, knowledge = data["classification"], data["knowledge"]
    for kind, model, relations, sections in (
        ("discipline", m.Discipline, work.discipline_relations, ("primary_disciplines", "related_disciplines")),
        ("subdiscipline", m.Subdiscipline, work.subdiscipline_relations, ("subdisciplines",)),
    ):
        links = _links(
            ((key, "primary" if primary else "related", status) for key, primary, status in
             relations.values_list(kind + "_id", "is_primary", "review_status")),
            ((r["id"], "primary" if r.get("is_primary") else "related", None)
             for section in sections for r in classification[section]),
        )
        for key, name, status in model.objects.filter(pk__in=links).order_by("name", "pk").values_list(
                "pk", "name", "editorial_status"):
            add(kind, key, name, status=status, **links[str(key)])

    topics = _links(
        ((key, "topic", status) for key, status in work.topic_relations.values_list("topic_id", "review_status")),
        ((r["id"], "topic", None) for r in knowledge["topics"]),
    )
    for entry in knowledge["topics"]:
        if entry.get("legacy_compatibility"):
            topics[str(entry["id"])].update(source="legacy", read_only=True)
    for key, name, status in m.Topic.objects.filter(pk__in=topics).order_by("name", "pk").values_list(
            "pk", "name", "editorial_status"):
        add("topic", key, name, status=status, **topics[str(key)])
    nodes = _links(work.node_relations.values_list("node_id", "role", "status"),
                   ((r["id"], r.get("role"), None) for r in knowledge["nodes"]))
    for key, name, node_type, status in m.KnowledgeNode.objects.filter(pk__in=nodes).order_by(
            "canonical_name_zh", "pk").values_list("pk", "canonical_name_zh", "node_type", "status"):
        add("knowledge_node", key, name, node_type=node_type, status=status, **nodes[str(key)])

    bib = data["bibliography"]
    publisher = bib.get("publisher_authority", bib.get("publisher_authority_id"))
    publishers = _links([(edition.publisher_authority_id, "", None)], [(publisher, "", None)])
    for key, name, status in m.PublisherAuthority.objects.filter(pk__in=publishers).order_by("pk").values_list(
            "pk", "canonical_name", "editorial_status"):
        add("publisher", key, name, status=status, **publishers[str(key)])

    # These are addresses of the parent pages, not EvidenceCuration UUIDs.
    for group, kind in (("knowledge_node", "node"), ("topic", "topic"), ("scholar_profile", "scholar")):
        for row in result[group]:
            target = {field: row[field] for field in ("id", "label", "source", "in_preview", "read_only") if field in row}
            result["evidence_curation"].append({**target, "kind": kind})
            if kind == "node" and has_capability(user, Capability.EDIT_DRAFT_AUTHORITY):
                result["concept_usage"].append(target)

    # Only one hop out of this work. An adjacent endpoint does not become a new target.
    for group, parent, model, prefix, display in (
        ("knowledge_relation", "knowledge_node", m.KnowledgeRelation, "node", "canonical_name_zh"),
        ("scholar_relation", "scholar_profile", m.ScholarRelation, "scholar", "person__preferred_name"),
    ):
        ids = [r["id"] for r in result[parent]]
        left, right = "source_" + prefix, "target_" + prefix
        edges = model.objects.filter(Q(**{left + "_id__in": ids}) | Q(**{right + "_id__in": ids}))
        active = (m.KnowledgeNode if prefix == "node" else m.ScholarProfile).objects.values("pk")
        edges = edges.filter(**{left + "_id__in": active, right + "_id__in": active})
        for key, a, b, a_name, b_name, role, status in edges.order_by("pk").values_list(
                "pk", left + "_id", right + "_id", left + "__" + display, right + "__" + display,
                "relation_type", "status"):
            add(group, key, f"{a_name} · {b_name}", source_id=str(a), target_id=str(b), role=role, status=status)

    paths = m.ReadingPathItem.objects.filter(
        Q(edition=edition) | Q(edition__isnull=True), work=work, status="active")
    for key, name, status in m.ReadingPath.objects.filter(pk__in=paths.values("reading_path_id")).order_by(
            "pk").values_list("pk", "title", "status"):
        add("reading_path", key, name, status=status)
    events = m.TheoryTimelineEvent.objects.filter(
        Q(subject_edition=edition) | Q(subject_edition__isnull=True), work=work, merged_into__isnull=True)
    for key, name, status in events.order_by("start_year", "pk").values_list("pk", "title", "review_status"):
        add("timeline_event", key, name, status=status)
    if work_row.get("write_allowed") is True:
        for revision in _knowledge_sources(edition, user):
            add("knowledge_source", revision.pk, f"正文修订 {revision.revision}", asset_id=str(revision.asset_id))

    placements = m.RecommendationIssueItem.objects.filter(
        Q(linked_edition=edition) | Q(linked_edition__isnull=True),
        Q(linked_work=work) | Q(linked_work__isnull=True, planned_work=work))
    issues = visible_issues(user).filter(pk__in=placements.values("issue_id"))
    for key, name in issues.order_by("pk").values_list("pk", "title"):
        add("recommendation_issue", key, name, read_only=True)
    original = _links([(work.translation_of_id, "original", None)],
                      [(data["work"].get("translation_of"), "original", None)])
    related = m.Work.objects.filter(Q(pk__in=original) | Q(translation_of=work)).exclude(pk=work.pk)
    for key, name in related.order_by("pk").values_list("pk", "title"):
        add("related_work", key, name, read_only=True, **original.get(str(key), {"role": "translation"}))
    for key, label in ((work.cover_rendition_id, "封面"), (work.recommendation_rendition_id, "推荐图")):
        if key:
            add("media_rendition", key, label, read_only=True)
    return result

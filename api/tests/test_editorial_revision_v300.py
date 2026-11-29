from uuid import uuid4
import pytest
from hashlib import sha256
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from accounts.models import User
from catalog.models import (
    CanonicalObjectRevision,
    Asset,
    CatalogPublicationRevision,
    Contribution,
    CuratedClaim,
    DerivedClaim,
    Discipline,
    DomainChangeEvent,
    DocumentRevision,
    Edition,
    EditorialRevision,
    EvidenceSpan,
    IntelligenceStatus,
    KnowledgeProjectionDelivery,
    KnowledgePublicationEvent,
    KnowledgeNode,
    KnowledgeNodeSubdiscipline,
    KnowledgeNodeTopic,
    ProjectionState,
    PublicationState,
    Person,
    PublisherAuthority,
    Page,
    Subdiscipline,
    Topic,
    Work,
)
from catalog.services.dependency_engine import record_canonical_change
from catalog.services.knowledge_publication import (
    create_catalog_publication_event,
    process_knowledge_event,
)

from .editorial_fixtures import editorial_request


pytestmark = pytest.mark.django_db


def _user(role, suffix):
    return User.objects.create_user(
        username=f"v30-revision-{suffix}@example.org",
        email=f"v30-revision-{suffix}@example.org",
        display_name=f"编辑修订 {suffix}",
        role=role,
        password="Revision-Secure-Password-2026",
    )


def _published_work(title="正式作品原题"):
    work = Work.objects.create(document_type="book", title=title, language="zh-CN")
    edition = Edition.objects.create(
        work=work,
        public_slug=f"revision-{work.id}",
        state=PublicationState.PUBLISHED,
        published_at=timezone.now(),
    )
    return work, edition


def _active_catalog_revision(edition, *, title=None):
    revision = CatalogPublicationRevision.objects.create(
        edition=edition,
        revision=1,
        status=CatalogPublicationRevision.Status.ACTIVE,
        snapshot={"work": {"id": str(edition.work_id), "title": title or edition.work.title}},
        changed_fields=["catalog_publish"],
        content_fingerprint=sha256(f"{edition.id}:active".encode()).hexdigest(),
        metadata_ready=True,
        activated_at=timezone.now(),
    )
    edition.active_catalog_revision = revision
    edition.metadata_ready_at = timezone.now()
    edition.intelligence_status = IntelligenceStatus.ACTIVE
    edition.save(
        update_fields=[
            "active_catalog_revision",
            "metadata_ready_at",
            "intelligence_status",
            "updated_at",
        ]
    )
    return revision


def test_published_work_maintenance_creates_preview_then_editor_publishes_atomically(api_client):
    editor = _user(User.Role.EDITOR, "work")
    work, edition = _published_work()
    api_client.force_authenticate(editor)

    response = api_client.patch(
        f"/api/catalog/admin/library/works/{work.id}/sections/work/?edition={edition.id}",
        {
            "data": {
                "title": "正式作品修订题",
                "document_type": "book",
                "language": "zh-CN",
                "expected_updated_at": edition.updated_at.isoformat(),
                "expected_work_updated_at": work.updated_at.isoformat(),
            }
        },
        format="json",
    )

    assert response.status_code == 202
    revision_id = response.data["editorial_revision"]["id"]
    assert response.data["editorial_revision"]["status"] == "draft"
    assert response.data["editorial_revision"]["publish_url"] == (
        f"/catalog/admin/editorial-revisions/{revision_id}/publish/"
    )
    assert response.data["data"]["work"]["title"] == "正式作品修订题"
    work.refresh_from_db()
    assert work.title == "正式作品原题"

    published = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{revision_id}/publish/",
        {},
        format="json",
    )

    assert published.status_code == 200
    work.refresh_from_db()
    assert work.title == "正式作品修订题"
    assert work.normalized_title == "正式作品修订题".casefold()
    revision = EditorialRevision.objects.get(pk=revision_id)
    assert revision.status == EditorialRevision.Status.PUBLISHED
    event = DomainChangeEvent.objects.get(
        object_type="work",
        object_id=work.id,
        change_kind=DomainChangeEvent.ChangeKind.UPDATE,
    )
    assert event.changed_fields == ["title"]
    assert event.canonical_revision == 1
    assert ProjectionState.objects.filter(
        object_type="work",
        object_id=work.id,
        status=ProjectionState.Status.STALE,
    ).exists()


def test_work_draft_isolated_then_catalog_event_preserves_active_on_failure(
    api_client,
    settings,
):
    settings.KNOWLEDGE_EVENT_MAX_ATTEMPTS = 1
    editor = _user(User.Role.EDITOR, "work-catalog-event")
    work, edition = _published_work("仍在服务的正式题名")
    previous = _active_catalog_revision(edition)
    api_client.force_authenticate(editor)

    created = api_client.post(
        "/api/catalog/admin/editorial-revisions/",
        {
            "target_type": "work",
            "target_id": str(work.id),
            "patch": {"title": "等待投影切换的新题名"},
        },
        format="json",
    )

    assert created.status_code == 201
    assert KnowledgePublicationEvent.objects.count() == 0
    assert CatalogPublicationRevision.objects.filter(edition=edition).count() == 1
    work.refresh_from_db()
    assert work.title == "仍在服务的正式题名"

    published = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{created.data['id']}/publish/",
        {},
        format="json",
    )

    assert published.status_code == 200
    event = KnowledgePublicationEvent.objects.get(
        object_type="work",
        object_id=work.id,
        event_type=KnowledgePublicationEvent.EventType.CATALOG_UPDATED,
    )
    assert event.domain_event.object_type == "work"
    assert event.domain_event.catalog_revision_id == event.catalog_revision_id
    assert event.catalog_revision.snapshot["work"]["title"] == "等待投影切换的新题名"
    assert event.catalog_revision.provenance["editorial_revision_id"] == created.data["id"]
    edition.refresh_from_db()
    previous.refresh_from_db()
    assert edition.active_catalog_revision_id == previous.id
    assert previous.status == CatalogPublicationRevision.Status.ACTIVE
    assert event.catalog_revision.status == CatalogPublicationRevision.Status.PREPARING

    ProjectionState.objects.filter(
        object_type="work",
        object_id=work.id,
    ).update(status=ProjectionState.Status.FAILED)
    processed = process_knowledge_event(event.id)

    edition.refresh_from_db()
    previous.refresh_from_db()
    processed.catalog_revision.refresh_from_db()
    assert processed.status == KnowledgePublicationEvent.Status.DEAD_LETTER
    assert processed.catalog_revision.status == CatalogPublicationRevision.Status.FAILED
    assert edition.active_catalog_revision_id == previous.id
    assert previous.status == CatalogPublicationRevision.Status.ACTIVE


def test_workbench_followup_edition_publish_reuses_editorial_catalog_event(api_client):
    editor = _user(User.Role.EDITOR, "work-event-coalesce")
    work, edition = _published_work("合并前题名")
    edition.publication_mode = "bibliographic"
    edition.save(update_fields=["publication_mode", "updated_at"])
    person = Person.objects.create(preferred_name="已确认作者", sort_name="已确认作者", authority_status="verified")
    Contribution.objects.create(edition=edition, person=person, role="author", approved=True)
    api_client.force_authenticate(editor)
    created = api_client.post(
        "/api/catalog/admin/editorial-revisions/",
        {
            "target_type": "work",
            "target_id": str(work.id),
            "patch": {"title": "合并后的题名"},
        },
        format="json",
    )
    published = api_client.post(
        f"/api/catalog/admin/library/works/{work.pk}/publication/?edition={edition.pk}",
        {"confirm_warnings": True},
        format="json",
    )
    assert published.status_code == 200
    first = KnowledgePublicationEvent.objects.get()

    assert first.catalog_revision.provenance["editorial_revision_id"] == created.data["id"]
    assert KnowledgePublicationEvent.objects.count() == 1
    assert CatalogPublicationRevision.objects.filter(edition=edition).count() == 1


def test_published_workbench_sections_merge_into_one_publishable_revision(api_client):
    editor = _user(User.Role.EDITOR, "work-sections")
    work, edition = _published_work("多分区正式作品")
    edition.publisher = "旧出版社"
    edition.publication_year = 2001
    edition.save(update_fields=["publisher", "publication_year", "updated_at"])
    person = Person.objects.create(
        preferred_name="新作者",
        sort_name="新作者",
        authority_status=Person.AuthorityStatus.DRAFT,
    )
    api_client.force_authenticate(editor)

    title_draft = api_client.patch(
        f"/api/catalog/admin/library/works/{work.id}/sections/work/?edition={edition.id}",
        {
            "data": {
                "title": "多分区草稿题名",
                "document_type": "book",
                "language": "zh-CN",
            },
            "confirm_section": False,
        },
        format="json",
    )
    bibliography_draft = api_client.patch(
        f"/api/catalog/admin/library/works/{work.id}/sections/bibliography/?edition={edition.id}",
        {
            "data": {
                "publisher": "新出版社",
                "publication_date": "2026-08-25",
                "publication_year": 2026,
            },
            "confirm_section": False,
        },
        format="json",
    )
    contributors_draft = api_client.patch(
        f"/api/catalog/admin/library/works/{work.id}/sections/contributors/?edition={edition.id}",
        {
            "data": {
                "contributors": [
                    {"person_id": str(person.id), "role": "author", "order": 0}
                ]
            },
            "confirm_section": False,
        },
        format="json",
    )
    reader_draft = api_client.patch(
        f"/api/catalog/admin/library/works/{work.id}/sections/reader/?edition={edition.id}",
        {
            "data": {"reader_rendition_policy": "ocr"},
            "confirm_section": False,
        },
        format="json",
    )

    assert [
        title_draft.status_code,
        bibliography_draft.status_code,
        contributors_draft.status_code,
        reader_draft.status_code,
    ] == [202, 202, 202, 202]
    work.refresh_from_db()
    edition.refresh_from_db()
    assert work.title == "多分区正式作品"
    assert edition.publisher == "旧出版社"
    assert edition.publication_year == 2001
    assert edition.reader_rendition_policy == "auto"
    assert not Contribution.objects.filter(edition=edition).exists()

    active = EditorialRevision.objects.get(
        target_type=EditorialRevision.TargetType.WORK,
        target_id=work.id,
        status=EditorialRevision.Status.DRAFT,
    )
    assert set(active.changed_fields) == {
        "title",
        "bibliography",
        "contributors",
        "reader",
    }
    assert EditorialRevision.objects.filter(
        target_type=EditorialRevision.TargetType.WORK,
        target_id=work.id,
        status=EditorialRevision.Status.SUPERSEDED,
    ).count() == 3
    assert reader_draft.data["editorial_revision"]["id"] == str(active.id)
    assert reader_draft.data["data"]["work"]["title"] == "多分区草稿题名"
    assert reader_draft.data["data"]["bibliography"]["publisher"] == "新出版社"
    assert reader_draft.data["data"]["contributors"]["items"][0]["display_name"] == "新作者"
    assert reader_draft.data["data"]["reader"]["reader_rendition_policy"] == "ocr"

    published = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{active.id}/publish/",
        {},
        format="json",
    )

    assert published.status_code == 200
    work.refresh_from_db()
    edition.refresh_from_db()
    assert work.title == "多分区草稿题名"
    assert edition.publisher == "新出版社"
    assert edition.publication_date.isoformat() == "2026-08-25"
    assert edition.publication_year == 2026
    assert edition.reader_rendition_policy == "ocr"
    assert list(
        edition.contributions.values_list("person_id", "role", "approved")
    ) == [(person.id, "author", True)]
    event = DomainChangeEvent.objects.get(
        object_type="work",
        object_id=work.id,
        change_kind=DomainChangeEvent.ChangeKind.UPDATE,
    )
    from catalog.services.knowledge_publication import normalize_changed_fields
    assert set(event.changed_fields) == set(normalize_changed_fields(
        ["title", "bibliography", "contributors", "reader"], event_type="catalog_updated",
    ))


def test_admin_work_page_preview_materializes_saved_workbench_revision(api_client):
    editor = _user(User.Role.EDITOR, "work-preview")
    work, edition = _published_work("预览前正式题名")
    edition.publisher = "预览前出版社"
    edition.publication_year = 2001
    edition.save(update_fields=["publisher", "publication_year", "updated_at"])
    person = Person.objects.create(
        preferred_name="预览草稿作者",
        sort_name="预览草稿作者",
        authority_status=Person.AuthorityStatus.DRAFT,
    )
    discipline = Discipline.objects.create(
        name="预览草稿学科",
        slug="preview-draft-discipline",
        code="PREVIEW-DRAFT",
        editorial_status="published",
    )
    topic = Topic.objects.create(
        name="预览草稿主题",
        slug="preview-draft-topic",
        editorial_status="published",
    )
    node = KnowledgeNode.objects.create(
        node_type=KnowledgeNode.NodeType.THEORY_TRADITION,
        canonical_name_zh="预览草稿理论",
        slug="preview-draft-theory",
        status="published",
    )
    api_client.force_authenticate(editor)

    for section, values in (
        (
            "work",
            {
                "title": "管理员实际预览题名",
                "document_type": "book",
                "language": "zh-CN",
                "abstract": "只存在于待发布修订中的摘要。",
            },
        ),
        (
            "bibliography",
            {
                "publisher": "管理员实际预览出版社",
                "publication_date": "2026-08-25",
                "publication_year": 2026,
            },
        ),
        (
            "contributors",
            {
                "contributors": [
                    {"person_id": str(person.id), "role": "author", "order": 0}
                ]
            },
        ),
        (
            "classification",
            {
                "disciplines": [{"id": str(discipline.id), "is_primary": True}],
                "subdisciplines": [],
            },
        ),
        (
            "knowledge",
            {
                "theories": [],
                "topics": [{"id": str(topic.id), "is_primary": True}],
                "nodes": [
                    {
                        "id": str(node.id),
                        "role": "foundational_work",
                        "strength": "high",
                        "is_primary": True,
                        "evidence_page": 3,
                        "evidence_text": "草稿中的理论关系证据。",
                    }
                ],
            },
        ),
    ):
        saved = api_client.patch(
            f"/api/catalog/admin/library/works/{work.id}/sections/{section}/?edition={edition.id}",
            {"data": values, "confirm_section": False},
            format="json",
        )
        assert saved.status_code == 202

    preview = api_client.get(
        f"/api/catalog/admin/page-preview/editions/{edition.id}/"
    )

    assert preview.status_code == 200
    assert preview.data["editorial_revision"]["status"] == "draft"
    assert set(preview.data["editorial_revision"]["changed_fields"]) == {
        "title",
        "abstract",
        "bibliography",
        "contributors",
        "classification",
        "knowledge",
    }
    assert preview.data["work"]["title"] == "管理员实际预览题名"
    assert preview.data["work"]["abstract"] == "只存在于待发布修订中的摘要。"
    assert preview.data["work"]["edition"]["publisher"] == "管理员实际预览出版社"
    assert preview.data["work"]["edition"]["publication_date"] == "2026-08-25"
    assert preview.data["work"]["edition"]["contributors"][0]["person"][
        "preferred_name"
    ] == "预览草稿作者"
    assert preview.data["work"]["disciplines"][0]["name"] == "预览草稿学科"
    assert preview.data["work"]["topics"][0]["name"] == "预览草稿主题"
    assert preview.data["work"]["theories"][0]["name"] == "预览草稿理论"
    assert preview.data["work"]["theory_associations"][0]["evidence"][0][
        "quote"
    ] == "草稿中的理论关系证据。"
    work.refresh_from_db()
    edition.refresh_from_db()
    assert work.title == "预览前正式题名"
    assert edition.publisher == "预览前出版社"


def test_published_knowledge_node_patch_stays_draft_until_single_editor_confirm(api_client):
    editor = _user(User.Role.EDITOR, "node")
    node = KnowledgeNode.objects.create(
        node_type=KnowledgeNode.NodeType.DEBATE,
        canonical_name_zh="原争论问题",
        slug="original-debate-question",
        summary="原摘要",
        status="published",
        published_at=timezone.now(),
    )
    api_client.force_authenticate(editor)

    draft = editorial_request(api_client, "patch",
        f"/api/catalog/admin/theory-system/nodes/{node.id}/",
        {"summary": "经过编辑确认前仍不公开的新摘要"},
        format="json",
        HTTP_X_EDITOR_OWNER=str(editor.pk),
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )

    assert draft.status_code == 202
    assert draft.data["summary"] == "经过编辑确认前仍不公开的新摘要"
    revision_id = draft.data["editorial_revision"]["id"]
    node.refresh_from_db()
    assert node.summary == "原摘要"

    published = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{revision_id}/publish/",
        {},
        format="json",
    )

    assert published.status_code == 200
    node.refresh_from_db()
    assert node.summary == "经过编辑确认前仍不公开的新摘要"
    assert node.versions.filter(change_note="知识工作室编辑草稿").exists()
    assert DomainChangeEvent.objects.filter(
        object_type="knowledge_node",
        object_id=node.id,
        canonical_revision=1,
    ).exists()


def test_published_node_normalized_taxonomy_links_publish_through_revision(api_client):
    editor = _user(User.Role.EDITOR, "node-taxonomy")
    discipline = Discipline.objects.create(
        name="3.0 修订测试学科",
        slug="political-science-revision",
        code="POL-REV",
        editorial_status="published",
    )
    subdiscipline = Subdiscipline.objects.create(
        discipline=discipline,
        name="3.0 修订测试子学科",
        slug="political-sociology-revision",
        editorial_status="published",
    )
    topic = Topic.objects.create(
        name="国家能力",
        slug="state-capacity-revision",
        editorial_status="published",
    )
    node = KnowledgeNode.objects.create(
        node_type=KnowledgeNode.NodeType.THEORY_TRADITION,
        canonical_name_zh="国家理论",
        slug="state-theory-revision",
        status="published",
    )
    api_client.force_authenticate(editor)

    draft = editorial_request(api_client, "patch",
        f"/api/catalog/admin/theory-system/nodes/{node.id}/",
        {
            "subdiscipline_links": [
                {
                    "subdiscipline_id": str(subdiscipline.id),
                    "is_primary": True,
                    "relation_role": "home",
                    "status": "published",
                }
            ],
            "topic_links": [
                {
                    "topic_id": str(topic.id),
                    "relation_label": "核心主题",
                    "status": "published",
                }
            ],
        },
        format="json",
        HTTP_X_EDITOR_OWNER=str(editor.pk),
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )

    assert draft.status_code == 202
    assert not KnowledgeNodeSubdiscipline.objects.filter(node=node).exists()
    assert not KnowledgeNodeTopic.objects.filter(node=node).exists()
    revision_id = draft.data["editorial_revision"]["id"]
    published = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{revision_id}/publish/",
        {},
        format="json",
    )
    assert published.status_code == 200
    assert KnowledgeNodeSubdiscipline.objects.filter(
        node=node,
        subdiscipline=subdiscipline,
        status="published",
    ).exists()
    assert KnowledgeNodeTopic.objects.filter(
        node=node,
        topic=topic,
        status="published",
    ).exists()


def test_legacy_reviewer_is_normalized_to_editor_for_revision_publication(api_client):
    reviewer = _user(User.Role.REVIEWER, "reviewer")
    node = KnowledgeNode.objects.create(
        node_type=KnowledgeNode.NodeType.THEORY_TRADITION,
        canonical_name_zh="审核兼容理论",
        slug="reviewer-compatible-theory",
        status="published",
    )
    api_client.force_authenticate(reviewer)
    created = api_client.post(
        "/api/catalog/admin/editorial-revisions/",
        {
            "target_type": "knowledge_node",
            "target_id": str(node.id),
            "patch": {"definition": "审核者准备的草稿"},
            "change_note": "兼容旧审核账号",
        },
        format="json",
    )
    assert created.status_code == 201
    published = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{created.data['id']}/publish/",
        {},
        format="json",
    )
    assert published.status_code == 200


def test_generic_revision_endpoint_covers_other_published_knowledge_targets(api_client):
    editor = _user(User.Role.EDITOR, "topic")
    topic = Topic.objects.create(
        name="原主题",
        slug="original-topic",
        description="正式主题原说明",
        editorial_status="published",
    )
    from catalog.models import KnowledgeNode, KnowledgeNodeTopic
    node = KnowledgeNode.objects.create(node_type="concept", canonical_name_zh="用于主题发布测试的概念", slug="topic-evidence-concept", status="published")
    KnowledgeNodeTopic.objects.create(topic=topic, node=node, status="published")
    api_client.force_authenticate(editor)
    created = api_client.post(
        "/api/catalog/admin/editorial-revisions/",
        {
            "target_type": "topic",
            "target_id": str(topic.id),
            "patch": {"description": "主题编辑草稿说明"},
        },
        format="json",
    )
    assert created.status_code == 201
    topic.refresh_from_db()
    assert topic.description == "正式主题原说明"
    published = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{created.data['id']}/publish/",
        {},
        format="json",
    )
    assert published.status_code == 200
    topic.refresh_from_db()
    assert topic.description == "主题编辑草稿说明"


def test_publish_rejects_stale_base_revision_without_touching_canonical(api_client):
    editor = _user(User.Role.EDITOR, "conflict")
    work, _edition = _published_work("冲突前题名")
    api_client.force_authenticate(editor)
    created = api_client.post(
        "/api/catalog/admin/editorial-revisions/",
        {
            "target_type": "work",
            "target_id": str(work.id),
            "patch": {"title": "过期草稿题名"},
        },
        format="json",
    )
    assert created.status_code == 201
    record_canonical_change(
        object_type="work",
        object_id=work.id,
        change_kind="update",
        changed_fields=["abstract"],
        actor=editor,
        idempotency_key=f"test-external-change:{work.id}",
    )

    conflict = api_client.post(
        f"/api/catalog/admin/editorial-revisions/{created.data['id']}/publish/",
        {},
        format="json",
    )

    assert conflict.status_code == 409
    assert conflict.data["code"] == "editorial_revision_conflict"
    work.refresh_from_db()
    assert work.title == "冲突前题名"
    assert CanonicalObjectRevision.objects.get(
        object_type="work", object_id=work.id
    ).current_revision == 1
    assert EditorialRevision.objects.get(pk=created.data["id"]).status == "draft"


def test_claim_candidate_decision_requires_permission_and_returns_bounded_remaining(api_client):
    work, edition = _published_work("Claim 决策作品")
    asset = Asset.objects.create(
        edition=edition,
        kind=Asset.Kind.NORMALIZED,
        file=SimpleUploadedFile("claim.pdf", b"%PDF-1.4 claim"),
        sha256="a" * 64,
        byte_size=16,
        page_count=1,
        status=Asset.Status.READY,
        validation_status=Asset.ValidationStatus.VALID,
        is_current=True,
    )
    page = Page.objects.create(
        asset=asset,
        index=1,
        text="制度分类会塑造治理对象。",
        normalized_text="制度分类会塑造治理对象。",
        text_source=Page.TextSource.EMBEDDED,
    )
    document_revision = DocumentRevision.objects.create(
        asset=asset,
        revision=1,
        parser_name="pymupdf",
        parser_version="1.26",
        source_checksum="b" * 64,
        text_checksum="c" * 64,
        is_active=True,
    )
    evidence = EvidenceSpan.objects.create(
        document_revision=document_revision,
        page=page,
        page_number=1,
        original_text="制度分类会塑造治理对象。",
        normalized_text="制度分类会塑造治理对象。",
        content_hash="d" * 64,
        quality=0.92,
        is_stale=False,
    )
    claim = DerivedClaim.objects.create(
        document_revision=document_revision,
        primary_evidence=evidence,
        work=work,
        edition=edition,
        proposition="制度分类会塑造治理对象。",
        subject="制度分类",
        predicate="塑造",
        object="治理对象",
        attribution=DerivedClaim.Attribution.AUTHOR_CLAIM,
        claim_type=DerivedClaim.ClaimType.CAUSAL,
        prompt_key="claim-extraction",
        prompt_version="1",
        model_provider="local",
        model_name="shadow",
        quality_score=0.92,
        importance_score=0.88,
        fingerprint="e" * 64,
        status=DerivedClaim.Status.ACTIVE,
        shadow=True,
    )
    reader = _user(User.Role.READER, "claim-reader")
    api_client.force_authenticate(reader)
    denied = api_client.post(
        f"/api/catalog/admin/works/{work.id}/claim-candidates/{claim.id}/decision/",
        {"action": "accept"},
        format="json",
    )
    assert denied.status_code == 403

    editor = _user(User.Role.EDITOR, "claim-editor")
    api_client.force_authenticate(editor)
    accepted = api_client.post(
        f"/api/catalog/admin/works/{work.id}/claim-candidates/{claim.id}/decision/",
        {
            "action": "accept_with_edit",
            "proposition": "制度分类参与塑造治理对象。",
            "editorial_note": "编辑依据原文调整措辞。",
        },
        format="json",
    )
    assert accepted.status_code == 200
    assert accepted.data["curated_claim"]["status"] == CuratedClaim.Status.DRAFT
    assert accepted.data["curated_claim"]["proposition"] == "制度分类参与塑造治理对象。"
    assert accepted.data["curated_claim"]["evidence"][0]["locator"]["page"] == 1
    assert len(accepted.data["remaining_candidates"]) <= 5
    assert all(row["id"] != str(claim.id) for row in accepted.data["remaining_candidates"])

    preview = api_client.get(
        f"/api/catalog/admin/page-preview/editions/{edition.id}/"
    )
    assert preview.status_code == 200
    preview_claims = preview.data["work"]["curated_claims"]["core_viewpoint"]
    assert [row["proposition"] for row in preview_claims] == [
        "制度分类参与塑造治理对象。"
    ]
    assert preview_claims[0]["evidence"][0]["locator"]["page"] == 1

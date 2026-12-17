from __future__ import annotations

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, PolymorphicProxySerializer, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from ingestion.models import ProcessingJob, UploadItem
from catalog.models import HealthIncident, PromptRegistryEntry, ResearchTaskProfile
from catalog.editorial_read import AdminPrivateResponseMixin

from common.permissions import (
    CanAccessBackOffice,
    CanManageQueryLexicon,
    CanManagePromptRegistry,
    CanRetryJobs,
    CanViewQueryLexicon,
    CanViewEvidence,
    CanViewSystemStatus,
    IsCatalogEditor,
)
from common.capabilities import Capability, has_capability

from catalog.services.backoffice import (
    knowledge_workspace,
    projection_status,
    query_lexicon_term_inspector,
    system_status_snapshot,
)
from catalog.services.admin_workspace import build_admin_workspace
from catalog.serializers import AdminWorkPagePreviewSerializer
from catalog.publication_command_views import PublicationReadView
from catalog.services.query_lexicon.operations import (
    enqueue_query_lexicon_reconciliation,
    reconcile_preview,
    serialize_job,
)


class AdminQueryLexiconWorkspaceView(APIView):
    """Read-only inspector plus explicit dry-run/reconcile actions."""

    def get_permissions(self):
        return [CanManageQueryLexicon()] if self.request.method == "POST" else [CanViewQueryLexicon()]

    def get(self, request):
        from catalog.services.query_lexicon.operations import query_lexicon_workspace

        payload = query_lexicon_workspace(
                query=request.query_params.get("q", ""),
                entity_type=request.query_params.get("entity_type", ""),
                limit=request.query_params.get("limit", 60),
            )
        payload["permissions"] = {
            "can_manage": CanManageQueryLexicon().has_permission(request, self),
        }
        return Response(payload)

    def post(self, request):
        action = str(request.data.get("action") or "").strip().casefold()
        if action == "dry_run":
            try:
                return Response(reconcile_preview())
            except Exception as exc:
                return Response(
                    {"status": "failed", "error_category": exc.__class__.__name__, "detail": str(exc)[:500]},
                    status=status.HTTP_409_CONFLICT,
                )
        if action == "reconcile":
            try:
                job = enqueue_query_lexicon_reconciliation(actor=request.user)
                return Response(serialize_job(job), status=status.HTTP_202_ACCEPTED)
            except Exception as exc:
                return Response(
                    {"status": "failed", "error_category": exc.__class__.__name__, "detail": str(exc)[:500]},
                    status=status.HTTP_409_CONFLICT,
                )
        return Response({"detail": "action 必须是 dry_run 或 reconcile。"}, status=status.HTTP_400_BAD_REQUEST)


class AdminQueryLexiconTermInspectorView(APIView):
    permission_classes = [CanViewQueryLexicon]

    def get(self, request):
        return Response(
            query_lexicon_term_inspector(
                query=request.query_params.get("q", ""),
                entity_type=request.query_params.get("entity_type", ""),
                limit=request.query_params.get("limit", 60),
            )
        )


class AdminKnowledgeWorkspaceView(AdminPrivateResponseMixin, APIView):
    permission_classes = [CanAccessBackOffice, CanViewEvidence]

    def get(self, request):
        from catalog.services.knowledge_studio import knowledge_studio_workspace

        # Keep the established candidate overview in the response while the
        # Studio adds a bounded read model over canonical, derived and draft
        # stores.  All mutations remain on their specialist endpoints.
        payload = knowledge_workspace(
            status=request.query_params.get("status", "pending"),
            entity_type=request.query_params.get("entity_type", ""),
            work_id=request.query_params.get("work_id", ""),
        )
        payload["studio"] = knowledge_studio_workspace(
            query=request.query_params.get("q", ""),
            object_type=request.query_params.get("object_type", ""),
            selected_type=request.query_params.get("selected_type", ""),
            selected_id=request.query_params.get("selected_id", ""),
            limit=request.query_params.get("limit", 40),
            reviewer=request.user,
        )
        return Response(payload)


def _prompt_registry_row(prompt: PromptRegistryEntry) -> dict:
    return {
        "id": str(prompt.id),
        "key": prompt.key,
        "version": prompt.version,
        "capability": prompt.capability,
        "task_profile_key": prompt.task_profile_key,
        "content": prompt.content,
        "output_schema": prompt.output_schema,
        "provider_guidance": prompt.provider_guidance,
        "content_hash": prompt.content_hash,
        "schema_hash": prompt.schema_hash,
        "status": prompt.status,
        "created_by": str(prompt.created_by_id) if prompt.created_by_id else None,
        "activated_by": (
            str(prompt.activated_by_id) if prompt.activated_by_id else None
        ),
        "activated_at": prompt.activated_at,
        "created_at": prompt.created_at,
        "updated_at": prompt.updated_at,
    }


class AdminPromptRegistryView(APIView):
    """Immutable prompt revisions with explicit Superadmin activation."""

    permission_classes = [CanManagePromptRegistry]

    def get(self, request):
        queryset = PromptRegistryEntry.objects.all()
        key = str(request.query_params.get("key") or "").strip()
        status_value = str(request.query_params.get("status") or "").strip()
        if key:
            queryset = queryset.filter(key=key)
        if status_value:
            queryset = queryset.filter(status=status_value)
        try:
            limit = max(1, min(int(request.query_params.get("limit", 100)), 200))
        except (TypeError, ValueError):
            limit = 100
        profiles = list(
            ResearchTaskProfile.objects.filter(is_active=True)
            .order_by("key")
            .values(
                "key",
                "version",
                "name",
                "prompt_key",
                "required_capability",
            )
        )
        return Response(
            {
                "immutable_revisions": True,
                "activation_requires_superadmin": True,
                "results": [
                    _prompt_registry_row(row)
                    for row in queryset.order_by("key", "-version")[:limit]
                ],
                "active_task_profiles": profiles,
            }
        )

    def post(self, request):
        from common.ai_runtime import AICapability
        from catalog.services.research.prompt_registry import (
            activate_prompt_revision,
            create_prompt_revision,
        )

        action = str(request.data.get("action") or "create_revision").strip().casefold()
        try:
            if action == "create_revision":
                output_schema = request.data.get("output_schema") or {}
                provider_guidance = request.data.get("provider_guidance") or {}
                if not isinstance(output_schema, dict):
                    return Response(
                        {"output_schema": ["output_schema 必须是 JSON 对象。"]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if not isinstance(provider_guidance, dict):
                    return Response(
                        {"provider_guidance": ["provider_guidance 必须是 JSON 对象。"]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                capability = str(request.data.get("capability") or "").strip()
                if capability not in AICapability.VALUES:
                    return Response(
                        {"capability": ["请选择已注册的 AI capability。"]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                prompt = create_prompt_revision(
                    key=request.data.get("key", ""),
                    capability=capability,
                    content=request.data.get("content", ""),
                    output_schema=output_schema,
                    actor=request.user,
                    task_profile_key=request.data.get("task_profile_key", ""),
                    provider_guidance=provider_guidance,
                )
                return Response(
                    _prompt_registry_row(prompt),
                    status=status.HTTP_201_CREATED,
                )
            if action == "activate":
                prompt = get_object_or_404(
                    PromptRegistryEntry,
                    pk=request.data.get("prompt_id"),
                )
                return Response(
                    _prompt_registry_row(
                        activate_prompt_revision(prompt=prompt, actor=request.user)
                    )
                )
        except (PermissionError, ValueError) as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {"detail": "action 必须是 create_revision 或 activate。"},
            status=status.HTTP_400_BAD_REQUEST,
        )


class AdminProjectionStatusView(APIView):
    permission_classes = [CanViewEvidence]

    def get(self, request, target_type, target_id):
        return Response(projection_status(target_type=target_type, target_id=target_id))


class AdminSystemStatusView(APIView):
    permission_classes = [CanViewSystemStatus]

    def get(self, request):
        return Response(system_status_snapshot())


class AdminFunctionalHealthView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [CanViewSystemStatus(), CanRetryJobs()]
        return [CanViewSystemStatus()]

    def get(self, request):
        from catalog.services.system_health import functional_health_snapshot

        return Response(functional_health_snapshot())

    def post(self, request):
        from catalog.services.system_health import (
            functional_health_snapshot,
            request_recovery,
            run_health_probe,
        )

        action = str(request.data.get("action") or "").strip().casefold()
        if action == "run_probe":
            try:
                run = run_health_probe(
                    str(request.data.get("probe_key") or ""),
                    source="manual",
                    actor=request.user,
                )
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            return Response({
                "id": str(run.id),
                "probe_key": run.probe_key,
                "status": run.status,
                "snapshot": functional_health_snapshot(),
            })
        if action == "recover":
            recovery_action = str(request.data.get("recovery_action") or "").strip().casefold()
            elevated_capability = {
                "recover_query_lexicon": Capability.MANAGE_QUERY_LEXICON,
                "recover_semantic_queue": Capability.MANAGE_SEMANTIC_INDEX,
            }.get(recovery_action)
            if elevated_capability and not has_capability(request.user, elevated_capability):
                return Response(
                    {"detail": "当前账户不能执行该系统恢复动作。"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            incident = get_object_or_404(HealthIncident, pk=request.data.get("incident_id"))
            try:
                recovery, created = request_recovery(
                    incident,
                    action=recovery_action,
                    actor=request.user,
                    request_key=str(request.data.get("idempotency_key") or ""),
                )
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            return Response({
                "id": str(recovery.id),
                "status": recovery.status,
                "action": recovery.action,
                "created": created,
            }, status=status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK)
        return Response(
            {"detail": "action 必须是 run_probe 或 recover。"},
            status=status.HTTP_400_BAD_REQUEST,
        )


class AdminIntakeWorkspaceView(AdminPrivateResponseMixin, APIView):
    permission_classes = [CanAccessBackOffice]

    def get(self, request, item_id):
        item = UploadItem.objects.select_related("edition__work").filter(pk=item_id).first()
        if item is None:
            return Response({"detail": "上架项目不存在。"}, status=status.HTTP_404_NOT_FOUND)
        if item.edition_id is None:
            from catalog.services.admin_workflow import build_intake_workflow

            legacy = {
                "mode": "intake",
                "context": {
                    "item_id": str(item.id),
                    "title": item.source_filename,
                    "filename": item.source_filename,
                    "return_href": "/admin/review",
                },
                "workflow": build_intake_workflow(item),
                "data": {
                    "file": {
                        "filename": item.source_filename,
                        "status": item.status,
                        "workflow_state": item.workflow_state,
                        "error_code": item.error_code,
                        "error_message": item.error_message,
                        "can_retry": item.status == UploadItem.Status.FAILED,
                    }
                },
                "candidates": {},
                "permissions": {"can_edit": True, "can_publish": False},
                "queue": {"return_href": "/admin/review"},
            }
            return Response(legacy)
        return Response(
            build_admin_workspace(
                item.edition,
                user=request.user,
                mode="intake",
                item=item,
            )
        )


class AdminWorkPagePreviewView(PublicationReadView):
    permission_classes = [CanViewEvidence]

    def get(self, request, edition_id):
        from catalog.models import Edition, EditorialRevision
        from catalog.services.editorial_revision import serialize_editorial_revision
        from catalog.services.publication_commands import catalog_publication_state, editorial_draft_applies_to_edition
        from ingestion.models import UploadItem

        edition = get_object_or_404(
            Edition.objects.select_related("work", "active_catalog_revision").prefetch_related(
                "assets__pages",
                "contributions__person",
                "work__editions",
                "work__knowledge_relations",
                "work__discipline_relations__discipline",
                "work__subdiscipline_relations__subdiscipline",
                "work__node_relations__node",
                "work__node_relations__evidence",
            ),
            pk=edition_id,
        )
        from catalog.services.publication_desk import check_version
        from catalog.services.publication_commands import PublicationCommandError, prepare_revision

        def check_saved_version():
            expected = request.query_params.get("version")
            fingerprint = request.query_params.get("fingerprint")
            if expected is None and fingerprint is None:
                return
            fresh = Edition.objects.select_related("work").get(pk=edition.pk)
            check_version(fresh, expected)
            if fingerprint != prepare_revision(fresh)["fingerprint"]:
                raise PublicationCommandError("保存内容已变化，请返回发布前检查重新读取。")

        try:
            check_saved_version()
        except PublicationCommandError as error:
            return Response({"detail": str(error), "code": "publication.changed"}, status=409)
        from catalog.services.field_decisions import formal_field_values
        publication_values, _ = formal_field_values(edition)
        normalized = edition.assets.filter(
            pk=publication_values.get("reader_asset"),
            kind="normalized",
            is_current=True,
            status="ready",
        ).order_by("-version").first()
        if publication_values.get("publication_mode") == Edition.PublicationMode.BIBLIOGRAPHIC:
            normalized = None
        draft_revision = EditorialRevision.objects.filter(
            target_type=EditorialRevision.TargetType.WORK,
            target_id=edition.work_id,
            status=EditorialRevision.Status.DRAFT,
        ).order_by("-revision").first()
        if not editorial_draft_applies_to_edition(draft_revision, edition):
            draft_revision = None
        data = AdminWorkPagePreviewSerializer(
            edition.work,
            context={
                "request": request,
                "preview_edition": edition,
                "publication_values": publication_values,
                "editorial_preview": (
                    draft_revision.materialized_preview if draft_revision else None
                ),
            },
        ).data
        intake_item = (
            UploadItem.objects.filter(edition=edition)
            .order_by("-updated_at", "-created_at")
            .first()
        )
        return_url = (
            f"/admin/intake/{intake_item.id}"
            if intake_item is not None and edition.state != "published"
            else f"/admin/library/works/{edition.work_id}?edition={edition.id}"
        )
        publication = catalog_publication_state(edition)
        try:
            check_saved_version()
        except PublicationCommandError as error:
            return Response({"detail": str(error), "code": "publication.changed"}, status=409)
        return Response({
            "preview_mode": True,
            "publication_state": publication["public_state"],
            "editorial_state": edition.state,
            "publication": publication,
            "editorial_revision": (
                serialize_editorial_revision(draft_revision)
                if draft_revision is not None
                else None
            ),
            "public_url": publication["public_url"],
            "pdf_preview_url": f"/api/distribution/admin/assets/{normalized.id}/preview/" if normalized else "",
            "return_url": return_url,
            "work": data,
        })


class TopicPreviewCurationSerializer(serializers.Serializer):
    association_notes = serializers.DictField(required=False)
    question_node_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    debate_node_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    concept_node_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    edition_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    foundational_edition_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    disputed_edition_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    related_scholar_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    reading_path_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200, required=False)
    issue_ids = serializers.ListField(child=serializers.UUIDField(), max_length=50, required=False)
    featured_source_id = serializers.UUIDField(allow_null=True, required=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise ValidationError({"non_field_errors": ["主题预览只接受明确的编排字段。"]})
        values = super().to_internal_value(data)
        from catalog.services.public_topics import CURATION_IDS
        from catalog.topic_associations import validate_association_notes
        notes = values.pop("association_notes", None)
        selection = {key: [str(item) for item in value] if isinstance(value, list) else str(value) if value else None
                     for key, value in values.items()}
        if notes is not None:
            selection["association_notes"] = notes
            validate_association_notes(selection, CURATION_IDS)
        return selection


class TopicPreviewRequestSerializer(serializers.Serializer):
    curation = TopicPreviewCurationSerializer(required=False)
    parent = serializers.UUIDField(allow_null=True, required=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise ValidationError({"non_field_errors": ["主题预览只接受上级主题与编排选择，不保存任何资料。"]})
        result = super().to_internal_value(data)
        if result.get("parent") is not None:
            result["parent"] = str(result["parent"])
        return result


class ScholarPreviewRequestSerializer(serializers.Serializer):
    featured_source_id = serializers.UUIDField(allow_null=True, required=False)
    reading_path_ids = serializers.ListField(child=serializers.UUIDField(), max_length=100, required=False)
    essential_work_ids = serializers.ListField(child=serializers.UUIDField(), max_length=100, required=False)
    recommended_work_ids = serializers.ListField(child=serializers.UUIDField(), max_length=24, required=False)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise ValidationError({"non_field_errors": ["学者预览只接受原文、作品和阅读路径选择。"]})
        values = super().to_internal_value(data)
        return {key: [str(item) for item in value] if isinstance(value, list) else str(value) if value else None for key, value in values.items()}


class AdminKnowledgeObjectPreviewView(AdminPrivateResponseMixin, APIView):
    """Protected draft/public preview backed by the public serializer contract."""

    permission_classes = [CanViewEvidence]

    def _version(self, object_type, object_id):
        from catalog.editorial_read import current_editorial_version
        from catalog.services.knowledge_studio import KnowledgeObjectEditorAdapter
        return current_editorial_version(KnowledgeObjectEditorAdapter.TARGET_TYPES.get(object_type), object_id)

    def _response(self, payload, object_type, object_id, version):
        if payload is None:
            return Response({"detail": "知识对象不存在，或对象类型与标识不匹配。"}, status=404)
        if version is None or self._version(object_type, object_id) != version:
            return Response({"detail": "生成预览期间保存内容已变化，请重新读取。", "code": "preview_changed"}, status=409)
        return Response({**payload, "edit_version": version})

    def _expected(self, request, version):
        from django.utils.crypto import constant_time_compare
        values = request.query_params.getlist("edit_version")
        if len(values) > 1 or values and (not version or not constant_time_compare(values[0], version)):
            return Response({"detail": "保存内容已变化，请返回编辑页重新检查。", "code": "preview_changed"}, status=409)
        return None

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(
        operation_id="admin_knowledge_object_preview",
        parameters=[
            OpenApiParameter("object_type", OpenApiTypes.STR, OpenApiParameter.PATH),
            OpenApiParameter("object_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("edit_version", OpenApiTypes.STR, description="Optional exact saved edit_version. Stale or repeated values return 409. The response includes the current edit_version and is rechecked before return."),
            OpenApiParameter("review", OpenApiTypes.STR, description="Use 1 with edit_version for read-only knowledge publication checks, public-field changes and settings. Unsaved overrides are not accepted in this mode."),
            OpenApiParameter("featured_source_id", {"type": "string", "maxLength": 36},
                description="Scholar only. UUID of this scholar's saved curation reference; an empty value clears the unsaved choice. Omit to retain the saved draft."),
            OpenApiParameter("reading_path_ids", {"type": "string", "maxLength": 3699},
                description="Scholar only. One comma-separated list of at most 100 UUIDs; an empty value clears manual selections. Omit to retain the saved draft. Automatic public associations remain."),
        ],
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 403: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT},
        description="Protected KnowledgePreviewPayload envelope with existing draft/published perspectives and their public serializer data. Optional scholar selections affect only an in-memory draft copy; no data is saved.",
    )
    def get(self, request, object_type, object_id):
        from catalog.services.knowledge_studio import knowledge_object_preview_payload

        version = self._version(object_type, object_id)
        conflict = self._expected(request, version)
        if conflict is not None:
            return conflict
        params = request.query_params.copy()
        params.pop("edit_version", None)
        review_values = params.pop("review", [])
        if review_values and (review_values != ["1"] or params or not request.query_params.get("edit_version")):
            raise ValidationError("发布检查必须绑定已保存版本，不能混入未保存的选择。")
        overrides = None
        if params:
            if object_type != "scholar":
                raise ValidationError("只有学者预览接受未保存的引语与阅读路径选择。")
            from catalog.services.public_scholars import scholar_preview_overrides
            overrides = scholar_preview_overrides(params)
        payload = knowledge_object_preview_payload(
            object_type=object_type,
            object_id=str(object_id),
            reviewer=request.user,
            scholar_preview_overrides=overrides,
        )
        if review_values and payload is not None:
            from catalog.services.knowledge_publication_review import knowledge_publication_review
            try:
                payload["publication_review"] = knowledge_publication_review(
                    object_type=object_type, object_id=object_id, payload=payload, actor=request.user,
                )
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
        return self._response(payload, object_type, object_id, version)

    @extend_schema(
        operation_id="admin_topic_selection_preview",
        request=PolymorphicProxySerializer(component_name="KnowledgeSelectionPreviewRequest", serializers=[TopicPreviewRequestSerializer, ScholarPreviewRequestSerializer], resource_type_field_name=None),
        parameters=[OpenApiParameter("object_type", OpenApiTypes.STR, OpenApiParameter.PATH),
            OpenApiParameter("object_id", OpenApiTypes.UUID, OpenApiParameter.PATH),
            OpenApiParameter("edit_version", OpenApiTypes.STR, description="Optional exact saved version. Overrides remain unsaved; response includes edit_version. Stale or repeated versions return 409.")],
        responses={200: OpenApiTypes.OBJECT, 400: OpenApiTypes.OBJECT, 403: OpenApiTypes.OBJECT, 404: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT},
        description="Read-only Topic or Scholar selection preview. Large UUID selections use the request body; only an in-memory draft copy changes. The published perspective is unchanged. No record, revision or task is written.",
    )
    def post(self, request, object_type, object_id):
        from catalog.services.knowledge_studio import knowledge_object_preview_payload

        if object_type not in {"topic", "scholar"} or set(request.query_params) - {"edit_version"}:
            raise ValidationError("此操作只支持主题或学者的只读选择预览。")
        version = self._version(object_type, object_id)
        conflict = self._expected(request, version)
        if conflict is not None:
            return conflict
        body = (ScholarPreviewRequestSerializer if object_type == "scholar" else TopicPreviewRequestSerializer)(data=request.data)
        body.is_valid(raise_exception=True)
        overrides = {"scholar_preview_overrides" if object_type == "scholar" else "topic_preview_overrides": body.validated_data}
        payload = knowledge_object_preview_payload(object_type=object_type, object_id=str(object_id),
            reviewer=request.user, **overrides)
        return self._response(payload, object_type, object_id, version)


class AdminProjectionRefreshView(APIView):
    """Queue a bounded, explicit projection refresh without touching source data."""

    permission_classes = [IsCatalogEditor]

    def post(self, request, target_type, target_id):
        from catalog.services.projection_refresh import queue_projection_refresh

        try:
            force_value = request.data.get("force", False)
            force = force_value is True or str(force_value).strip().casefold() in {"1", "true", "yes"}
            job = queue_projection_refresh(
                target_type=target_type,
                target_id=str(target_id),
                actor=request.user,
                force=force,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "job_id": str(job.id),
                "status": job.status,
                "target_type": target_type,
                "target_id": str(target_id),
                "queued": bool(job.task_id and job.status == ProcessingJob.Status.PENDING),
                "detail": "已建立幂等投影刷新任务，具体投影由现有 worker 处理。",
            },
            status=status.HTTP_202_ACCEPTED,
        )

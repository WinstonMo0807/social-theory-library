"""Protected continuation endpoints for interactive curation stages.

The public and existing admin clients remain unchanged.  A visible local
agent can fetch one persisted source window and submit one result through the
same service guards used by the worker and by the MCP draft boundary.
"""
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import PermissionDenied
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.editorial_read import AdminPrivateResponseMixin
from catalog.models import CurationArtifact, DocumentRevision, KnowledgeCompilation
from catalog.services.knowledge_compilation import (
    agent_packet,
    compilation_data,
    configure,
    submit_agent_result,
)
from catalog.services.intelligence import control_run
from common.permissions import IsKnowledgeEditor


EDITOR_OWNER = OpenApiParameter(
    "X-Editor-Owner",
    str,
    location=OpenApiParameter.HEADER,
    required=True,
    description="必须与当前登录编辑账户一致，用于阻止会话切换后的写请求。",
)


def require_editor_owner(request):
    if request.headers.get("X-Editor-Owner") != str(request.user.pk):
        raise PermissionDenied("登录账户已变化，请重新读取当前编纂页面。")


class AgentStageResultInput(serializers.Serializer):
    input_hash = serializers.CharField(max_length=64)
    run_version = serializers.IntegerField(min_value=1)
    output = serializers.JSONField()
    executor_label = serializers.CharField(max_length=160, allow_blank=False, trim_whitespace=True)

    def validate_output(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("代理产物必须是JSON对象。")
        return value


class AgentStagePacketSerializer(serializers.Serializer):
    artifact_id = serializers.UUIDField()
    run_id = serializers.UUIDField()
    run_version = serializers.IntegerField()
    input_hash = serializers.CharField()
    stage = serializers.IntegerField()
    unit = serializers.CharField()
    prompt = serializers.CharField()
    schema = serializers.DictField()
    input = serializers.DictField()
    status = serializers.CharField()


class CompilationDataSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    edition_id = serializers.UUIDField()
    work_id = serializers.UUIDField()
    title = serializers.CharField()
    enabled = serializers.BooleanField()
    execution_mode = serializers.CharField()
    pending_refresh = serializers.BooleanField()
    refresh_error = serializers.DictField()
    next_refresh_at = serializers.DateTimeField(allow_null=True)
    refresh_failures = serializers.IntegerField()
    scope = serializers.DictField()
    profile_key = serializers.CharField()
    target_page_ids = serializers.ListField(child=serializers.UUIDField())
    run_id = serializers.UUIDField(allow_null=True)
    status = serializers.CharField()
    plan_version = serializers.IntegerField(allow_null=True)
    stage = serializers.IntegerField()
    coverage = serializers.DictField()
    excluded_page_count = serializers.IntegerField()
    error = serializers.DictField()
    waiting_artifact_id = serializers.UUIDField(allow_null=True)
    changeset_id = serializers.UUIDField(allow_null=True)
    updated_at = serializers.DateTimeField()
    waiting_packet = AgentStagePacketSerializer(allow_null=True)


class CompilationCommandInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=("configure", "resume"))
    enabled = serializers.BooleanField(required=False)
    scope = serializers.JSONField(required=False)
    profile_key = serializers.CharField(max_length=80, required=False, allow_blank=True)
    execution_mode = serializers.ChoiceField(choices=("provider", "agent"), required=False)
    target_page_ids = serializers.ListField(
        child=serializers.UUIDField(), max_length=30, required=False,
    )
    document_revision_id = serializers.UUIDField(required=False)


class AgentStageResultSerializer(serializers.Serializer):
    artifact_id = serializers.UUIDField()
    run_id = serializers.UUIDField()
    run_version = serializers.IntegerField()
    status = serializers.CharField()
    output_hash = serializers.CharField()


class AdminKnowledgeCompilationView(AdminPrivateResponseMixin, APIView):
    permission_classes = [IsKnowledgeEditor]

    @extend_schema(operation_id="catalog_admin_knowledge_compilation", responses=CompilationDataSerializer)
    def get(self, request, subscription_id):
        subscription = get_object_or_404(
            KnowledgeCompilation.objects.select_related("edition__work", "latest_run"),
            pk=subscription_id,
        )
        data = compilation_data(subscription, request.user)
        packet = None
        if data["waiting_artifact_id"]:
            artifact = get_object_or_404(CurationArtifact, pk=data["waiting_artifact_id"])
            packet = agent_packet(artifact, request.user)
        return Response({**data, "waiting_packet": packet})


class AdminKnowledgeCompilationCommandView(AdminPrivateResponseMixin, APIView):
    permission_classes = [IsKnowledgeEditor]

    @extend_schema(
        operation_id="catalog_admin_knowledge_compilation_command",
        parameters=[EDITOR_OWNER],
        request=CompilationCommandInput,
        responses=CompilationDataSerializer,
    )
    def post(self, request, subscription_id):
        require_editor_owner(request)
        payload = CompilationCommandInput(data=request.data)
        payload.is_valid(raise_exception=True)
        subscription = get_object_or_404(
            KnowledgeCompilation.objects.select_related("edition__work", "latest_run"),
            pk=subscription_id,
        )
        values = payload.validated_data
        if values["action"] == "resume":
            if not subscription.latest_run_id:
                raise serializers.ValidationError("当前编纂订阅还没有可恢复的任务。")
            control_run(subscription.latest_run_id, request.user, "resume")
        else:
            revision_id = values.get("document_revision_id")
            if revision_id:
                revision = get_object_or_404(
                    DocumentRevision.objects.select_related("asset__edition"),
                    pk=revision_id,
                    asset__edition=subscription.edition,
                )
            else:
                revision = getattr(subscription.edition.active_catalog_revision, "document_revision", None)
            if revision is None:
                raise serializers.ValidationError("当前版本没有可用于编纂的正文修订。")
            configure(
                revision,
                request.user,
                enabled=values.get("enabled", subscription.enabled),
                scope=values.get("scope", subscription.scope),
                profile_key=values.get("profile_key", subscription.profile_key),
                execution_mode=values.get("execution_mode", subscription.execution_mode),
                target_page_ids=values.get(
                    "target_page_ids",
                    list(subscription.target_pages.values_list("pk", flat=True)),
                ),
            )
        subscription.refresh_from_db()
        data = compilation_data(subscription, request.user)
        packet = None
        if data["waiting_artifact_id"]:
            artifact = get_object_or_404(CurationArtifact, pk=data["waiting_artifact_id"])
            packet = agent_packet(artifact, request.user)
        return Response({**data, "waiting_packet": packet})


class AdminAgentStagePacketView(AdminPrivateResponseMixin, APIView):
    permission_classes = [IsKnowledgeEditor]

    @extend_schema(operation_id="catalog_admin_agent_stage_packet", responses=AgentStagePacketSerializer)
    def get(self, request, artifact_id):
        artifact = get_object_or_404(CurationArtifact, pk=artifact_id)
        return Response(agent_packet(artifact, request.user))


class AdminAgentStageResultView(AdminPrivateResponseMixin, APIView):
    permission_classes = [IsKnowledgeEditor]

    @extend_schema(
        operation_id="catalog_admin_agent_stage_result",
        parameters=[EDITOR_OWNER],
        request=AgentStageResultInput,
        responses=AgentStageResultSerializer,
    )
    def post(self, request, artifact_id):
        require_editor_owner(request)
        payload = AgentStageResultInput(data=request.data)
        payload.is_valid(raise_exception=True)
        artifact = get_object_or_404(CurationArtifact, pk=artifact_id)
        saved = submit_agent_result(
            artifact.pk,
            request.user,
            input_hash=payload.validated_data["input_hash"],
            run_version=payload.validated_data["run_version"],
            output=payload.validated_data["output"],
            executor_label=payload.validated_data["executor_label"],
        )
        return Response({
            "artifact_id": str(saved.pk),
            "run_id": str(saved.run_id),
            "run_version": saved.run.version,
            "status": saved.status,
            "output_hash": saved.output_hash,
        })

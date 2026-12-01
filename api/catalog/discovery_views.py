from time import perf_counter

from common.permissions import CanReadLibrary
from django.utils.cache import patch_vary_headers
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import serializers
from catalog.media_views import PublicCoverMediaSerializer
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.services.discovery_sessions import (
    cancel_session, create_session, expand_session, first_page_session, get_session, normalize_filters,
    serialize_session, session_access, retry_session, DISPLAY_SORTS, DEFAULT_PASSAGE_LIMIT,
)
from catalog.services.api_contract import (
    CANONICAL_DISCOVERY_ENDPOINT,
    api_version,
    annotate_response,
)


class DiscoveryCreateSerializer(serializers.Serializer):
    q = serializers.CharField(min_length=2, max_length=1200)
    filters = serializers.DictField(required=False, default=dict)


class DiscoveryRetrySerializer(serializers.Serializer):
    expected_generation = serializers.IntegerField(min_value=1, max_value=32766)


class DiscoveryRemoveDocumentSerializer(DiscoveryRetrySerializer):
    edition_id = serializers.UUIDField()


class DiscoveryDeepProgressSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=(
        # Canonical public statuses are the six names below. The legacy/raw
        # values are accepted while existing workers roll forward; the
        # projection maps them to the canonical labels before presentation.
        "baseline_ready", "deep_queued", "deep_running", "completed", "partial", "unavailable",
        "pending", "queued", "running", "degraded", "disabled", "skipped", "failed",
    ))
    stage = serializers.CharField()
    completed = serializers.IntegerField(min_value=0)
    total = serializers.IntegerField(min_value=0)
    terminal = serializers.BooleanField()
    model = serializers.CharField(allow_blank=True)
    index_uid = serializers.CharField(allow_blank=True)
    index_generation = serializers.CharField(allow_blank=True)
    embedding_artifact = serializers.CharField(allow_blank=True)
    embedding_dimensions = serializers.IntegerField(allow_null=True, required=False)
    reranker_artifact = serializers.CharField(allow_blank=True)
    context_artifact = serializers.CharField(allow_blank=True)
    notice = serializers.CharField(allow_blank=True)
    started_at = serializers.DateTimeField(allow_null=True, required=False)
    updated_at = serializers.DateTimeField(allow_null=True, required=False)
    finished_at = serializers.DateTimeField(allow_null=True, required=False)


class DiscoveryTaskProgressSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    generation = serializers.IntegerField()
    status = serializers.CharField()
    terminal = serializers.BooleanField()
    stage = serializers.CharField()
    completed = serializers.IntegerField()
    total = serializers.IntegerField()
    unit = serializers.CharField()
    retryable = serializers.BooleanField()
    started_at = serializers.DateTimeField(allow_null=True)
    updated_at = serializers.DateTimeField()
    finished_at = serializers.DateTimeField(allow_null=True)
    deep = DiscoveryDeepProgressSerializer()


class DiscoveryRetrievalIdentitySerializer(serializers.Serializer):
    index_generation = serializers.CharField(allow_blank=True)
    index_uid = serializers.CharField(allow_blank=True)
    embedding_artifact = serializers.CharField(allow_blank=True)
    embedding_dimensions = serializers.IntegerField(allow_null=True, required=False)
    reranker_artifact = serializers.CharField(allow_blank=True)
    pipeline_version = serializers.CharField()


class DiscoveryWorkSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    title = serializers.CharField()
    slug = serializers.CharField(required=False)


class DiscoveryBibliographySerializer(serializers.Serializer):
    cover_url = serializers.CharField(allow_blank=True)
    cover_media = PublicCoverMediaSerializer(allow_null=True, required=False)
    original_title = serializers.CharField(allow_blank=True)
    publication_year = serializers.IntegerField(allow_null=True)
    publisher = serializers.CharField(allow_blank=True)
    language = serializers.CharField(allow_blank=True)
    page_count = serializers.IntegerField(allow_null=True)
    version_label = serializers.CharField(allow_blank=True)
    document_type = serializers.CharField(allow_blank=True)


class DiscoveryAttributionSerializer(serializers.Serializer):
    status = serializers.CharField()
    label = serializers.CharField()
    notice = serializers.CharField()


class ObservedSectionSerializer(serializers.Serializer):
    document_revision_id = serializers.UUIDField()
    role = serializers.CharField()
    exact = serializers.CharField(trim_whitespace=False)
    page = serializers.IntegerField(min_value=1)
    last_page = serializers.IntegerField(min_value=1)
    start = serializers.IntegerField(min_value=0)
    end = serializers.IntegerField(min_value=1)
    page_sha256 = serializers.CharField()


class DiscoveryPassageSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    is_new = serializers.BooleanField(required=False)
    excerpt = serializers.CharField()
    work = DiscoveryWorkSerializer()
    authors = serializers.ListField(child=serializers.CharField())
    asset_id = serializers.UUIDField()
    edition_id = serializers.UUIDField(required=False)
    document_revision_id = serializers.UUIDField()
    evidence_span_id = serializers.UUIDField(required=False)
    passage_id = serializers.UUIDField(required=False)
    pdf_page = serializers.IntegerField()
    printed_page = serializers.CharField(required=False)
    source_kind = serializers.CharField()
    source_revision = serializers.CharField()
    reader_url = serializers.CharField()
    locator_precision = serializers.CharField()
    context_reference = serializers.CharField()
    match_basis = serializers.ListField(child=serializers.CharField())
    deep_rank = serializers.IntegerField(required=False, min_value=1)
    deep_score = serializers.FloatField(required=False, allow_null=True)
    deep_context = serializers.DictField(required=False)
    bibliography = DiscoveryBibliographySerializer(required=False)
    section_title = serializers.CharField(required=False, allow_blank=True)
    observed_section = ObservedSectionSerializer(required=False)
    source_outline_path = serializers.ListField(child=serializers.CharField(), required=False)
    attribution = DiscoveryAttributionSerializer(required=False)


class DiscoveryEntitySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    is_new = serializers.BooleanField(required=False)
    kind = serializers.CharField()
    title = serializers.CharField()
    url = serializers.CharField()
    excerpt = serializers.CharField()
    portrait_url = serializers.CharField(required=False)
    portrait_media = PublicCoverMediaSerializer(allow_null=True, required=False)
    match_basis = serializers.ListField(child=serializers.CharField())


class DiscoveryCurationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    is_new = serializers.BooleanField(required=False)
    title = serializers.CharField()
    source_title = serializers.CharField()
    source_kind = serializers.CharField()
    recommendation_excerpt = serializers.CharField()
    url = serializers.CharField()
    linked_work_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    match_basis = serializers.ListField(child=serializers.CharField())


class DiscoveryWarningSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    channel = serializers.CharField(required=False)


class DiscoveryDocumentVersionSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    label = serializers.CharField()
    url = serializers.CharField()


class DiscoveryDocumentSerializer(serializers.Serializer):
    from catalog.services.discovery_documents import DOCUMENT_STATUSES
    edition_id = serializers.UUIDField()
    work_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=DOCUMENT_STATUSES)
    title = serializers.CharField()
    authors = serializers.ListField(child=serializers.CharField())
    bibliography = DiscoveryBibliographySerializer(allow_null=True)
    material_count = serializers.IntegerField(min_value=0)
    available_versions = DiscoveryDocumentVersionSerializer(many=True)
    url = serializers.CharField(allow_blank=True)


class DiscoveryDocumentsSerializer(serializers.Serializer):
    items = DiscoveryDocumentSerializer(many=True)
    counts = serializers.DictField(child=serializers.IntegerField())
    tracked = serializers.IntegerField(min_value=0)
    excluded_count = serializers.IntegerField(min_value=0)
    truncated = serializers.BooleanField()
    notice = serializers.CharField()


class DiscoveryResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    sort = serializers.ChoiceField(choices=DISPLAY_SORTS)
    added_count = serializers.IntegerField(min_value=0, help_text="本轮恢复或扩展后当前仍可访问的新增原文材料总数，包含未分页展示的结果。")
    documents = DiscoveryDocumentsSerializer()
    query = serializers.CharField()
    status = serializers.CharField(help_text="queued, running, partial, completed, failed or canceled")
    access_token = serializers.CharField(required=False)
    passages = DiscoveryPassageSerializer(many=True)
    entities = DiscoveryEntitySerializer(many=True)
    curation = DiscoveryCurationSerializer(many=True)
    deep_passages = DiscoveryPassageSerializer(many=True, required=False)
    deep_stage = DiscoveryDeepProgressSerializer(required=False)
    next_cursor = serializers.CharField(allow_null=True)
    can_expand = serializers.BooleanField()
    can_retry = serializers.BooleanField()
    task_progress = DiscoveryTaskProgressSerializer()
    retrieval_identity = DiscoveryRetrievalIdentitySerializer()
    warnings = DiscoveryWarningSerializer(many=True)
    coverage_summary = serializers.DictField()
    completed_channels = serializers.ListField(child=serializers.CharField())
    channels = serializers.DictField()
    counts = serializers.DictField()
    source_changed = serializers.BooleanField()
    expansion_count = serializers.IntegerField()
    generation = serializers.IntegerField()
    mode = serializers.CharField()
    original_query = serializers.CharField()
    filters = serializers.DictField()
    count = serializers.IntegerField()
    corpus_version = serializers.CharField()
    knowledge_version = serializers.CharField()
    pipeline_version = serializers.CharField()
    poll_after_ms = serializers.IntegerField(allow_null=True)
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    notice = serializers.CharField()
    api_version = serializers.CharField(required=False)
    canonical_endpoint = serializers.CharField(required=False)
    deprecated = serializers.BooleanField(required=False)
    status_url = serializers.CharField(required=False)


class DiscoveryContextSerializer(serializers.Serializer):
    result_id = serializers.UUIDField()
    document_revision_id = serializers.UUIDField()
    asset_id = serializers.UUIDField()
    excerpt = serializers.CharField()
    blocks = serializers.ListField(child=serializers.DictField())
    before = serializers.CharField()
    after = serializers.CharField()
    reader_url = serializers.CharField()
    locator_precision = serializers.CharField()
    source_kind = serializers.CharField()
    notice = serializers.CharField()
    source = DiscoveryPassageSerializer(required=False)
    same_work_count = serializers.IntegerField(required=False)
    same_work_results = DiscoveryPassageSerializer(many=True, required=False)
    previous_result_id = serializers.UUIDField(allow_null=True, required=False)
    next_result_id = serializers.UUIDField(allow_null=True, required=False)


SESSION_TOKEN = OpenApiParameter("X-Discovery-Token", str, OpenApiParameter.HEADER,
                                description="Anonymous search capability returned once at creation; do not put in URLs.")


class DiscoveryView(APIView):
    permission_classes = [CanReadLibrary]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        expected = request.headers.get("X-Editor-Owner")
        if expected is not None and (not request.user.is_authenticated or expected != str(request.user.pk)):
            raise PermissionDenied("登录账户已变化，请重新读取当前检索。")

    def get_throttles(self):
        if self.request.method == "POST" or isinstance(self, LegacyDiscoverySearchView):
            self.throttle_scope = "semantic_search_user" if self.request.user.is_authenticated else "semantic_search_anon"
        return super().get_throttles()

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        patch_vary_headers(response, ["Authorization", "Cookie", "X-Discovery-Token"])
        return annotate_response(response, canonical_endpoint=CANONICAL_DISCOVERY_ENDPOINT,
                                 deprecated=isinstance(self, LegacyDiscoverySearchView))

    def payload(self, request, session, *, sort=None):
        try:
            limit = int(request.query_params.get("limit", DEFAULT_PASSAGE_LIMIT))
        except (TypeError, ValueError):
            raise ValidationError({"limit": "每页数量必须为整数。"})
        payload = serialize_session(
            session,
            session_access(session, request),
            cursor=request.query_params.get("cursor", ""),
            limit=limit,
            sort=request.query_params.get("sort", "relevance") if sort is None else sort,
        )
        payload["api_version"] = api_version()
        payload["canonical_endpoint"] = CANONICAL_DISCOVERY_ENDPOINT
        return payload


class DiscoverySearchView(DiscoveryView):
    include_first_page = False

    @extend_schema(request=DiscoveryCreateSerializer, responses={202: DiscoveryResponseSerializer})
    def post(self, request):
        serializer = DiscoveryCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        start = perf_counter()
        session, token = create_session(request, data["q"], normalize_filters(data["filters"]),
                                        retry_admission=self.include_first_page)
        admitted = perf_counter()
        if self.include_first_page:
            # Admission and enqueue have already committed. A busy HTTP worker
            # can return the same session immediately; subsequent GETs resume it.
            session = first_page_session(request, session, max_wait=2.4)
        current = perf_counter()
        payload = self.payload(request, session)
        if not self.include_first_page:
            payload["access_token"] = token
        payload["status_url"] = f"/api/catalog/discovery-search/{session.id}/"
        payload["api_version"] = api_version()
        payload["canonical_endpoint"] = CANONICAL_DISCOVERY_ENDPOINT
        ready = self.include_first_page and (payload["passages"] or payload["task_progress"]["terminal"])
        response = Response(payload, status=200 if ready else 202, headers={"Location": payload["status_url"]})
        response["Server-Timing"] = (
            f"stl_admit;dur={(admitted - start) * 1000:.1f}, "
            f"stl_wait;dur={(current - admitted) * 1000:.1f}, "
            f"stl_materialize;dur={(perf_counter() - current) * 1000:.1f}"
        )
        return annotate_response(response, canonical_endpoint=CANONICAL_DISCOVERY_ENDPOINT)


@extend_schema_view(post=extend_schema(
    request=DiscoveryCreateSerializer, responses={200: DiscoveryResponseSerializer, 202: DiscoveryResponseSerializer},
    description="提交检索并读取首批原文。后台仍在检索时，按 Location 读取进度。",
))
class DiscoverySearchFirstPageView(DiscoverySearchView):
    include_first_page = True


class DiscoverySearchDetailView(DiscoveryView):
    @extend_schema(parameters=[SESSION_TOKEN, OpenApiParameter("first_page", str, enum=["1"],
                               description="首次读取可短暂等待原文，仍使用相同的检索和核引记录。"), OpenApiParameter("cursor", str), OpenApiParameter("limit", int),
                               OpenApiParameter("sort", str, enum=DISPLAY_SORTS, default="relevance",
                                                description="仅排序本次已取得且重新核验的材料，不触发新检索。")],
                   responses=DiscoveryResponseSerializer)
    def get(self, request, session_id):
        start = perf_counter()
        session = get_session(request, session_id)
        fetched = perf_counter()
        if request.query_params.get("first_page") == "1" and not request.query_params.get("cursor"):
            session = first_page_session(request, session)
        current = perf_counter()
        response = Response(self.payload(request, session))
        response["Server-Timing"] = (
            f"stl_session;dur={(fetched - start) * 1000:.1f}, "
            f"stl_wait;dur={(current - fetched) * 1000:.1f}, "
            f"stl_materialize;dur={(perf_counter() - current) * 1000:.1f}"
        )
        return response


class DiscoverySearchExpandView(DiscoveryView):
    @extend_schema(parameters=[SESSION_TOKEN], request=None, responses={202: DiscoveryResponseSerializer})
    def post(self, request, session_id):
        current = get_session(request, session_id)
        session = expand_session(current, session_access(current, request))
        return Response(self.payload(request, session), status=202)


class DiscoverySearchCancelView(DiscoveryView):
    @extend_schema(parameters=[SESSION_TOKEN], request=None, responses=DiscoveryResponseSerializer)
    def post(self, request, session_id):
        session = cancel_session(get_session(request, session_id))
        return Response(self.payload(request, session))


class DiscoverySearchRetryView(DiscoveryView):
    @extend_schema(parameters=[SESSION_TOKEN], request=DiscoveryRetrySerializer,
                   responses={200: DiscoveryResponseSerializer, 202: DiscoveryResponseSerializer})
    def post(self, request, session_id):
        current = get_session(request, session_id)
        serializer = DiscoveryRetrySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session = retry_session(current, session_access(current, request),
                                expected_generation=serializer.validated_data["expected_generation"])
        return Response(self.payload(request, session), status=202 if session.status in {"queued", "running"} else 200)


class DiscoverySearchContextView(DiscoveryView):
    @extend_schema(parameters=[SESSION_TOKEN, OpenApiParameter("result_id", str, required=True)],
                   responses=DiscoveryContextSerializer)
    def get(self, request, session_id):
        from catalog.services.discovery_context import session_context
        session = get_session(request, session_id)
        return Response(session_context(session, request.query_params.get("result_id"), session_access(session, request)))


class DiscoverySearchRemoveDocumentView(DiscoveryView):
    @extend_schema(parameters=[SESSION_TOKEN], request=DiscoveryRemoveDocumentSerializer, responses=DiscoveryResponseSerializer)
    def post(self, request, session_id):
        from catalog.services.discovery_documents import remove_document
        current = get_session(request, session_id)
        serializer = DiscoveryRemoveDocumentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = remove_document(current, serializer.validated_data["edition_id"], session_access(current, request),
                                  expected_generation=serializer.validated_data["expected_generation"])
        return Response(self.payload(request, updated))


class LegacyDiscoverySearchView(DiscoveryView):
    """An explicit async successor for bookmarked pre-3.0.8 query URLs."""

    @extend_schema(responses={202: DiscoveryResponseSerializer})
    def get(self, request):
        filters = {key: request.query_params.getlist(key) for key in request.query_params
                   if key not in {"q", "limit", "debug", "sort", "relation", "max_per_work"}}
        for key in ("year_min", "year_max"):
            if key in filters:
                filters[key] = request.query_params.get(key)
        from catalog.services.discovery_sessions import DISPLAY_SORTS

        requested_sort = request.query_params.get("sort", "relevance")
        sort = {"year": "year_desc", "newest": "relevance"}.get(requested_sort, requested_sort)
        if sort not in DISPLAY_SORTS:
            raise ValidationError({"sort": "请选择相关度或出版年份排序。"})
        session, token = create_session(request, request.query_params.get("q", ""), normalize_filters(filters))
        payload = self.payload(request, session, sort=sort)
        payload.update({"access_token": token, "results": payload["passages"], "groups": {},
                        "stance_counts": {}, "q": session.query, "engine": "discovery_v308",
                        "search_version": "3.0.8", "status_url": f"/api/catalog/discovery-search/{session.id}/",
                        "api_version": api_version(), "canonical_endpoint": CANONICAL_DISCOVERY_ENDPOINT,
                        "deprecated": True,
                        "compatibility_notice": "观点检索已升级为异步三通道检索，请读取 status_url 获取原文、知识与策展结果；旧立场分组已退役。"})
        if requested_sort == "newest":
            payload["compatibility_notice"] += " 旧版入馆时间排序已退役，本次按相关度返回。"
        if sort != "relevance":
            payload["status_url"] += f"?sort={sort}"
        response = Response(payload, status=202, headers={"Location": payload["status_url"]})
        return annotate_response(
            response,
            canonical_endpoint=CANONICAL_DISCOVERY_ENDPOINT,
            deprecated=True,
        )

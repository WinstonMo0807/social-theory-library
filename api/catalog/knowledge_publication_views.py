from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import Edition, KnowledgePublicationEvent
from catalog.services.knowledge_publication import retry_knowledge_publication
from catalog.services.publication_commands import catalog_publication_state
from catalog.publication_command_views import PublicationReadView
from common.capabilities import Capability, has_capability
from common.permissions import CanAccessBackOffice


CONSUMER_LABELS = {
    "query_lexicon": "规范名称更新", "bibliographic_search": "书目检索更新",
    "fulltext": "正文检索处理", "semantic": "正文语义处理", "rag": "馆藏问答材料更新",
    "viewpoint": "观点检索更新", "knowledge_graph": "知识关联更新",
    "person_search": "学者检索更新", "recommendation": "相关推荐更新", "public_cache": "公开页面更新",
}


def publication_status(event, user, *, edition=None):
    if edition is None and event is not None and event.catalog_revision_id:
        edition = event.catalog_revision.edition
    visibility = catalog_publication_state(edition) if edition is not None else {}
    if event is None:
        return {"event_id": None, "state": "not_started", "label": "尚未开始智能内容更新", "can_retry": False, "failures": [], **visibility}
    failed = event.status in {"failed", "dead_letter"}
    complete = event.status == "completed"
    withdrawal = event.event_type == "catalog_withdrawn" or bool((event.payload.get("provenance") or {}).get("withdrawal"))
    capability = Capability.PUBLISH_WORK if event.catalog_revision_id else Capability.PUBLISH_AUTHORITY
    label = "智能内容更新异常" if failed else ("已退出智能检索" if withdrawal else "已进入智能检索") if complete else "智能内容处理中"
    if visibility:
        if visibility["publicly_visible"]:
            label = "书目已公开" + ("，部分智能处理异常" if failed else "，智能内容处理中" if not complete else "")
        elif visibility["public_state"] == "publishing":
            label = "已确认发布，公开版本尚未就绪"
    return {
        "event_id": str(event.pk), "state": "failed" if failed else "ready" if complete else "processing",
        "label": label,
        "can_retry": failed and has_capability(user, capability),
        "failures": [CONSUMER_LABELS.get(value, "智能内容处理") for value in event.deliveries.filter(status="failed").values_list("consumer", flat=True)],
        "pending": [CONSUMER_LABELS.get(value, "智能内容处理") for value in event.deliveries.filter(status__in=["pending", "processing"]).values_list("consumer", flat=True)],
        "withdrawal": withdrawal,
        **visibility,
    }


class PublicationStatusQuery(serializers.Serializer):
    object_type = serializers.ChoiceField(choices=("person", "scholar_profile", "topic", "knowledge_node", "discipline", "subdiscipline", "reading_path", "theory_school", "knowledge_relation"))
    object_id = serializers.UUIDField()


class AdminKnowledgePublicationStatusView(PublicationReadView):
    permission_classes = [CanAccessBackOffice]

    def get(self, request, edition_id=None):
        edition = None
        if edition_id:
            edition = get_object_or_404(Edition, pk=edition_id)
            events = KnowledgePublicationEvent.objects.filter(catalog_revision__edition_id=edition_id).exclude(
                status="dead_letter", last_error_code="publication_superseded",
            )
        else:
            query = PublicationStatusQuery(data=request.query_params)
            query.is_valid(raise_exception=True)
            events = KnowledgePublicationEvent.objects.filter(**query.validated_data)
        event = events.order_by("-created_at", "-pk").first()
        response = Response(publication_status(event, request.user, edition=edition))
        response["Cache-Control"] = "private, no-store"
        return response


class AdminKnowledgePublicationRetryView(PublicationReadView):
    permission_classes = [CanAccessBackOffice]

    def post(self, request, event_id):
        get_object_or_404(KnowledgePublicationEvent, pk=event_id)
        try:
            event = retry_knowledge_publication(event_id, actor=request.user)
        except PermissionError as exc:
            raise PermissionDenied(str(exc)) from exc
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(publication_status(event, request.user), status=status.HTTP_202_ACCEPTED)

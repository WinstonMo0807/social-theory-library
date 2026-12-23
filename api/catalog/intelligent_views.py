from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from .services import intelligent_capture as capture
from rest_framework.exceptions import ValidationError

from distribution.edge_budget import BudgetUnavailable
from .editorial_read import AdminPrivateResponseMixin
from .services.intelligent_frame import Frame
from .services.intelligent_guide import HINTS, LABELS, SECTIONS, guide
from .services.intelligent_materials import Reference, materials
from .intelligent_queue import PERMISSIONS, manage, preference
from .models import Edition
from .services.intelligent_review import review, check_source, Changed
from .services.intelligent_sources import SCALARS, GROUPS
from .workspace_receipt_views import actor_for


class BatchItem(serializers.Serializer):
    id = serializers.UUIDField()
    version = serializers.CharField(max_length=160)


class Hint(serializers.Serializer):
    kind = serializers.ChoiceField(choices=sorted(HINTS))
    value = serializers.CharField(max_length=85)


class Pin(serializers.Serializer):
    work = serializers.UUIDField()
    edition = serializers.UUIDField()
    passage = serializers.UUIDField()
    revision = serializers.UUIDField()
    digest = serializers.RegexField(r"^[a-f0-9]{64}$")


class Citation(serializers.Serializer):
    title = serializers.CharField(max_length=120)
    quote = serializers.CharField(max_length=240, allow_blank=True, trim_whitespace=False)


class Input(serializers.Serializer):
    frame = Frame(required=False)
    allow_question = serializers.BooleanField(default=False)
    citations = Citation(many=True, min_length=1, max_length=8, required=False)
    pin = Pin(required=False)
    placement_kind = serializers.ChoiceField(choices=["site","issue","scholar","topic","node","discipline","subdiscipline","reading_path","timeline_event"],required=False)
    placement = serializers.UUIDField(required=False)
    event = serializers.UUIDField(required=False)
    batch = serializers.UUIDField(required=False)
    cause = serializers.CharField(max_length=120,allow_blank=True,default="")
    group_index = serializers.IntegerField(min_value=0,max_value=4,default=None,allow_null=True)
    offset = serializers.IntegerField(min_value=0,max_value=1000000,default=0)
    task = serializers.ChoiceField(choices=sorted(LABELS), required=False)
    section = serializers.ChoiceField(choices=sorted(SECTIONS), required=False)
    intake = serializers.UUIDField(required=False)
    publication_id = serializers.UUIDField(required=False)
    media = serializers.UUIDField(required=False)
    candidate = serializers.UUIDField(required=False)
    candidate_kind = serializers.ChoiceField(choices=["field_enrichment","query_lexicon","new_authority","metadata","theory"], required=False)
    person = serializers.UUIDField(required=False)
    passage = serializers.UUIDField(required=False)
    revision = serializers.UUIDField(required=False)
    other = serializers.UUIDField(required=False)
    other_version = serializers.CharField(max_length=160, required=False)
    asset = serializers.UUIDField(required=False)
    page = serializers.IntegerField(min_value=1, required=False)
    hints = Hint(many=True, max_length=12, default=list)
    selected = serializers.ListField(child=serializers.IntegerField(min_value=1, max_value=46), max_length=16, default=list)
    allow_excerpt = serializers.BooleanField(default=False)
    reference_kind = serializers.ChoiceField(choices=["book", "person", "subject"], required=False)
    action = serializers.ChoiceField(choices=["quota", "citations", "references", "workload", "guide", "materials", "review", "verify", "preference", "list", "start", "status",
                                             "pause", "resume", "cancel", "resume_local"], default="review")
    kind = serializers.ChoiceField(choices=["catalog", "manual", "scholar", "topic", "theory", "issue"], default="catalog")
    edition = serializers.UUIDField(required=False, allow_null=True)
    version = serializers.CharField(max_length=160, required=False, allow_blank=True)
    fingerprint = serializers.CharField(max_length=64, required=False)
    command = serializers.CharField(max_length=240, allow_blank=True, default="")
    instruction = serializers.CharField(max_length=240, allow_blank=True, default="")
    online = serializers.BooleanField(default=False)
    cloud = serializers.BooleanField(default=False)
    values = serializers.DictField(required=False, default=dict)
    edited = serializers.ListField(child=serializers.CharField(max_length=60), max_length=80, default=list)
    scope = serializers.ChoiceField(choices=["library", "object"], required=False)
    field = serializers.ChoiceField(choices=sorted(SCALARS | GROUPS), required=False)
    hidden = serializers.BooleanField(required=False)
    object = Reference(required=False)
    refs = Reference(many=True, max_length=8, default=list)
    selected_editions = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=20, required=False)
    items = BatchItem(many=True, min_length=1, max_length=20, required=False)

    def validate_values(self, value):
        if len(value) > 40:
            raise ValidationError("书目字段过多。")
        for key, val in value.items():
            if key in GROUPS and isinstance(val, list) and len(val) <= 50 and all(
                    isinstance(n, str) and len(n) <= 240 for n in val):
                continue
            if key in SCALARS and (val is None or type(val) in (str, int) and len(str(val)) <= 600):
                continue
            raise ValidationError("只接受用于核对的短书目字段。")
        return value

    def validate(self, data):
        action = data["action"]
        if action == "quota":
            if set(self.initial_data) != {"action"}:
                raise ValidationError("查用量时不需要发送书目或问题。")
            return data
        frame = data.get("frame")
        if frame and (action != "guide" or data.get("section") != frame["section"]):
            raise ValidationError("页面已变化，请重新核对。")
        if data["allow_question"] and (not frame or not data["cloud"]):
            raise ValidationError("请先核对本次阅读问题。")
        if action == "citations":
            if (data.get("object", {}).get("kind") != "issue" or not data.get("version")
                    or not data.get("citations") or data["online"] or data["cloud"]
                    or set(self.initial_data) - {"action", "object", "version", "citations", "fingerprint", "online", "cloud"}):
                raise ValidationError("请在当前文章中核对出处，只查馆内材料。")
        elif "citations" in data:
            raise ValidationError("引文只能在馆内核对。")
        if action == "references":
            if (not data["online"] or data["cloud"] or not data.get("reference_kind")
                    or set(self.initial_data) - {"action", "online", "command", "reference_kind", "cloud"}):
                raise ValidationError("一次只核对一个公开检索词。")
        if action == "guide":
            if data.get("event") and data.get("section")!="timeline":
                raise ValidationError("请在时间线打开事件。")
            if bool(data.get("placement"))!=bool(data.get("placement_kind")) or data.get("placement") and data.get("section")!="materials":
                raise ValidationError("请重新打开内容编排。")
            if data.get("placement") and (data.get("task")!="reading" or any(
                    h["kind"]=="candidate" for h in data["hints"]) or any(data.get(key) for key in
                    ("edition","asset","media","publication_id","object","person","candidate","intake"))):
                raise ValidationError("请在当前推荐位选择公开作品。")
            if data.get("task") not in SECTIONS.get(data.get("section"), ()):
                raise ValidationError("请重新选择要核对的内容。")
            if bool(data.get("candidate")) != bool(data.get("candidate_kind")):
                raise ValidationError("请选择要审核的候选。")
            if data.get("pin") and (data.get("passage") or data["task"] not in
                    {"attribution","relation","taxonomy","reading","prose","consistency"}):
                raise ValidationError("请一次选用一处原文。")
            if bool(data.get("passage")) != bool(data.get("revision")):
                raise ValidationError("请选择带有版本的原文。")
            if data.get("passage") and data["task"] not in {"attribution", "relation"}:
                raise ValidationError("请核对原文的说话者或关系。")
            if (data.get("media") and data["section"] != "media" or
                    data.get("publication_id") and data["section"] != "publication"):
                raise ValidationError("页面已变化，请重新选择要核对的资料。")
            if sum(bool(data.get(k)) for k in ["intake", "publication_id", "media", "edition", "asset"]) > 1:
                raise ValidationError("请一次核对一个对象。")
            if (data.get("intake") or data.get("edition") or data.get("media")) and not data.get("version"):
                raise ValidationError("请先刷新当前版本。")
            if (data["section"] == "intake") != bool(data.get("intake")):
                raise ValidationError("请先打开收件记录。")
            if data["cloud"] and not (data["selected"] and data.get("fingerprint")):
                raise ValidationError("请先选好资料。")
        if action in {"resume", "resume_local", "pause", "cancel"} and not data.get("batch"):
            raise ValidationError("请刷新批次后再操作。")
        if "selected_editions" in data and action != "list":
            raise ValidationError("请先核对本页选中的版本。")
        if action == "start" and (not data.get("items") or len({i["id"] for i in data["items"]}) != len(data["items"])):
            raise ValidationError("请选择不同的草稿。")
        if action in ("review", "verify", "preference"):
            if (data["kind"] == "catalog" or action != "review") and not (data.get("edition") and data.get("version")):
                raise ValidationError("请先核对当前版本。")
            if data.get("edition") and data["kind"] != "catalog":
                raise ValidationError("对象类型不符。")
        if action in ("verify", "preference") and not data.get("fingerprint"):
            raise ValidationError("缺少本次来源。")
        if action == "preference" and not {"field", "scope", "hidden"} <= data.keys():
            raise ValidationError("请选择字段及偏好范围。")
        return data


class ReviewView(AdminPrivateResponseMixin, APIView):
    permission_classes = PERMISSIONS

    @extend_schema(request=Input, responses=OpenApiTypes.OBJECT)
    @capture.record("review")
    def post(self, request):
        actor = actor_for(request)
        if isinstance(request.data, dict) and request.data.get("action") == "draft_event":
            from .services.intelligent_archive import draft_event
            return Response(draft_event(actor, request.data))
        if isinstance(request.data, dict) and request.data.get("action") == "entry":
            from .services.intelligent_entry import entry
            return Response({"owner_id": str(actor.pk), **entry(request.data, actor)})
        if isinstance(request.data, dict) and request.data.get("action") == "answer":
            from .services.intelligent_answers import answer
            return Response({"owner_id": str(actor.pk), **answer(request.data, actor)})
        form = Input(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        capture.accepted(actor, data)
        action, edition = data["action"], data.get("edition")
        payload = {"owner_id": str(actor.pk), "edition": str(edition or "")}
        try:
            if action == "quota":
                from distribution.intelligent_budget import status
                from .intelligent import configured
                payload.update(quota=status(str(actor.pk)), configured=configured())
            elif action == "citations":
                from .services.intelligent_citations import trace
                payload.update(trace(data, actor))
            elif action == "references":
                from .services.intelligent_references import lookup
                payload.update(lookup(data["reference_kind"], data["command"], actor))
            elif action == "workload":
                from .services.intelligent_operations import workload
                payload.update(workload(actor,data))
            elif action == "guide":
                payload.update(guide(data, actor))
            elif action == "materials":
                payload.update(materials(data, actor))
            elif action == "review":
                payload.update(review(data, actor))
                if edition:
                    payload["preferences"] = preference(actor, edition)
            elif action in ("verify", "preference"):
                check_source(data, data["fingerprint"])
                if action == "preference":
                    payload["preferences"] = preference(actor, edition, data["field"], data["scope"], data["hidden"])
            else:
                payload.update(manage(actor, data))
        except Edition.DoesNotExist:
            raise Changed()
        except (BudgetUnavailable, OSError, ValueError, KeyError, TypeError):
            if action == "review" and "entries" in payload:
                payload["notes"].append("本机设置不可用，自动填入已暂停。")
            else:
                return Response({"detail": "助手暂不可用，仍可按原流程编辑。"}, status=503)
        return Response(payload)

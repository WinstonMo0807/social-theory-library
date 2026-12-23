"""STL Intelligent. Read-only, administrator-selected bibliographic lines, no generative publishing."""
import hashlib
import hmac
import json
import re
import time

import httpx
from django.conf import settings
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, OpenApiTypes
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from .services import intelligent_capture as capture

from common.permissions import IsLibraryAdmin, CanEditMetadata, CanRunEnrichment
from distribution.edge_budget import BudgetUnavailable
from distribution import intelligent_budget as budget
from .editorial_read import AdminPrivateResponseMixin
from .models import Edition
from .services.field_locks import state
from .services.workspace_edits import workspace_edit_version
from .workspace_receipt_views import actor_for

REMOTE = {"title", "publisher", "series", "responsibility_statement"}
FIELDS = REMOTE | {"publication_year", "isbn13"}
YEAR = re.compile(r"(?<!\d)(?:1[5-9]\d{2}|20\d{2})(?!\d)")
ISBN = re.compile(r"(?<!\d)97[89](?:[ -]?\d){10}(?!\d)")
SENSITIVE = re.compile(r"@|https?:|手机|电话|邮箱|身份证|地址|邮编|印刷厂|(?<!\d)1[3-9]\d{9}(?!\d)|\b(?:token|password|bearer)\b", re.I)
SIGNAL = re.compile(r"ISBN|[著编译]|出版|书名|丛书|版次|责任|版权|发行|CIP|《", re.I)


def pack(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def fragments(pages):
    """Only short, individually reviewable lines. Never concatenate or transmit a page."""
    lines, seen = [], set()
    for page, text in pages:
        for pos, line in enumerate(text[:2500].splitlines()):
            value = " ".join(line.split())
            if not 2 <= len(value) <= 90 or value in seen or SENSITIVE.search(value):
                continue
            signal = SIGNAL.search(value)
            if not signal and not (page <= 2 and pos < 4 and len(value) <= 38):
                continue
            seen.add(value)
            lines.append((0 if signal else 1, page, pos, value))
    return [{"page": p, "value": v} for _, p, _, v in sorted(lines)[:24]]


def valid_isbn(number):
    return len(number) == 13 and number.isascii() and number.isdigit() and sum(
        int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(number)
    ) % 10 == 0


def local(rows):
    years, books, notes, fields = {}, {}, [], {}
    for i, row in enumerate(rows):
        text = row["value"]
        for value in YEAR.findall(ISBN.sub("", text)):
            years[value] = i
        for raw in ISBN.findall(text):
            number = re.sub(r"\D", "", raw)
            if valid_isbn(number):
                books[number] = i
            else:
                notes.append("第 %s 页的 ISBN 校验未通过。" % row["page"])
    if len(years) == 1:
        value, i = next(iter(years.items()))
        if re.search(r"出版日期|出版时间|年.{0,5}版|版次|年出版", rows[i]["value"]):
            fields["publication_year"] = [i, value]
    elif years:
        notes.append("发现多个年份 " + "、".join(sorted(years)) + "，请核对版次。")
    if len(books) == 1:
        number, i = next(iter(books.items()))
        fields["isbn13"] = [i, number]
    elif books:
        notes.append("存在多个有效 ISBN，请核对装帧及版本。")
    return fields, notes


SERIES_EDITOR = re.compile(r"(?:丛书|书系|文库|译丛)\s*(?:总?主编|编委|总编|策划)|^总主编")
IMPRINT = re.compile(r"出版社|出版公司|出版集团|\bPress\b", re.I)
OLD_EDITION = re.compile(r"^(?:旧版|原版|初版|前版|上一版)\s*[:：]")


def person_name(value):
    return re.sub(r"^\[[^\]]{1,5}\]\s*", "", re.sub(r"\s+[著译]$", "", value)).strip()


def checked_match(name, n, value, rows):
    """A real substring can still belong to a different bibliographic role."""
    line = rows[n]["value"]
    if SERIES_EDITOR.search(line):
        return ""
    if name == "title":
        return value.removeprefix("《").removesuffix("》").strip()
    if name == "series":
        return value if re.search(r"丛书|书系|文库|译丛|丛刊|系列|\bseries\b", line, re.I) else ""
    if name == "publisher":
        if not IMPRINT.search(value) or OLD_EDITION.search(line) or re.search(r"\d{4}年|[:：]", value):
            return ""
        explicit = re.match(r"^(?:本版|本次出版|新版)\s*[:：]", line)
        if any(IMPRINT.search(r["value"]) and value not in r["value"]
               and not (explicit and OLD_EDITION.search(r["value"])) for r in rows):
            return ""
    if name == "responsibility_statement" and not re.search("[著编译]", value):
        return ""
    if name in {"authors", "translators"}:
        author = bool(re.search(r"作者|著者|著$|^by\b", line, re.I))
        translator = bool(re.search(r"译者|译$|translated by", line, re.I))
        if author == translator or author != (name == "authors"):
            return ""
        return person_name(value)
    if name == "version_label" and not re.fullmatch(r"第[一二三四五六七八九十百\d]+版|修订版|增订版|再版", value):
        return ""
    if name == "volume" and not re.fullmatch(r"第?[上中下一二三四五六七八九十百\d]+[卷册]", value):
        return ""
    return value


def grounded(text, rows):
    if not isinstance(text, str) or len(text) > 4096:
        raise ValueError("invalid response")
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate field")
        return dict(pairs)
    values = json.loads(text.strip().removeprefix("```json").removeprefix("```").removesuffix("```"),
                        object_pairs_hook=unique)
    if not isinstance(values, dict):
        raise ValueError("invalid response")
    result = {}
    for name in REMOTE:
        entry = values.get(name)
        if not isinstance(entry, list) or len(entry) != 2:
            continue
        n, value = entry
        if type(n) is not int or not 1 <= n <= len(rows) or not isinstance(value, str):
            continue
        if value != value.strip() or not 2 <= len(value) <= 80 or value not in rows[n-1]["value"]:
            continue
        value = checked_match(name, n-1, value, rows)
        if len(value) >= 2:
            result[name] = [n-1, value]
    return result


def configured():
    return (len(settings.STL_INTELLIGENT_SECRET) >= 32 and
            bool(re.fullmatch(r"https://stl-intelligent\.[a-z0-9-]+\.workers\.dev/v1/intake",
                              settings.STL_INTELLIGENT_URL)))


def signed_turn(body, actor, lane):
    """One reservation for one authenticated round trip. No transparent retries."""
    if not configured() or not body or len(body) > (15400 if lane=="study" else 2400):
        raise BudgetUnavailable("请减少材料，或等待免费服务可用。")
    payload = json.loads(body)
    task = payload.get("task") if isinstance(payload,dict) else None
    if (task in {"answer","study"} or lane in {"answer","study"}) and task!=lane:
        raise BudgetUnavailable("请核对本次回答所需的额度。")
    stamp = str(int(time.time()))
    signature = hmac.new(settings.STL_INTELLIGENT_SECRET.encode(), stamp.encode()+b"."+body, "sha256").hexdigest()
    receipt = budget.reserve_model(actor, lane)
    capture.reserved(receipt, lane, payload)
    try:
        response = httpx.post(settings.STL_INTELLIGENT_URL, content=body, follow_redirects=False, trust_env=False,
            headers={"Content-Type":"application/json","X-STL-Time":stamp,"X-STL-Signature":signature},
            timeout=httpx.Timeout(55.0 if lane=="study" else 42.0 if lane == "answer" else 20.0, connect=4.0))
        if response.status_code == 429 or (isinstance(response.status_code, int) and response.status_code >= 400 and "3036" in response.text[:1024]):
            capture.responded(receipt, status="limited")
            budget.settle(receipt, actor, stop=True)
            raise BudgetUnavailable("Cloudflare 已限流，今日停止模型请求。")
        response.raise_for_status()
        reply = response.json()
    except BudgetUnavailable:
        raise
    except Exception as exc:
        capture.responded(receipt, status="timeout" if isinstance(exc, httpx.TimeoutException) else "unknown")
        raise
    capture.responded(receipt, reply)
    return receipt, reply


def ask(rows, actor, task=None, lane="catalog"):
    from .services.intelligent_evidence import arrange
    order = arrange(task, rows)
    rows = [rows[i] for i in order]
    lines = [r["value"] for r in rows]
    body = pack({"task": task, "lines": lines} if task else lines)
    if not configured() or not rows or len(body) > 2400:
        raise BudgetUnavailable("请减少材料，或等待免费服务可用。")
    receipt, reply = signed_turn(body, actor, lane)
    if task:
        from .services.intelligent_review import parse_model
        result = parse_model(task, reply["text"], rows)
        if result.get("rows"):
            result = {**result,"rows":[order[i-1]+1 for i in result["rows"]]}
    else:
        result = grounded(reply["text"], rows)
    budget.settle(receipt, actor, reply.get("usage"))
    return result


def model_rows(rows, ids):
    # ISBN and publication dates are local checks. Keep mixed lines with a title or imprint.
    return [i for i in ids if not re.fullmatch(
        r"(?:(?:ISBN(?:-1[03])?\s*[:：]?\s*)?[\dXx -]{10,}|"
        r"(?:出版日期|出版时间|版次)?[\s:：]*\d{4}年(?:\d{1,2}月)?(?:\d{1,2}日)?(?:出版|第\d+版)?)",
        rows[i]["value"], re.I)]


def analyze(rows, actor, fingerprint, task=None, lane="catalog"):
    # The same accepted excerpt in the same revision reuses the result, not the model.
    tag = "stli:v5-glm-evidence:" + hashlib.sha256(pack([actor, task, fingerprint, rows])).hexdigest()
    result = cache.get(tag)
    if result is not None:
        return result, "复用本版本已核对过出处的候选，没有再次调用模型。"
    if cache.get(tag+":rejected"):
        return {}, "上次结果缺少依据。请更换材料后再核对。"
    if not cache.add(tag+":running", 1, timeout=50):
        raise BudgetUnavailable("同一材料正在核对，请稍后再试。")
    try:
        try:
            result = ask(rows, actor, task, lane)
        except ValueError:
            # Never consume another reservation on an unchanged, rejected reply.
            cache.set(tag+":rejected", True, timeout=86400)
            raise
        cache.set(tag, result, timeout=86400)
        return result, "已调用一次 Workers AI。请核对每个字段的原文。"
    finally:
        cache.delete(tag+":running")


class Request(serializers.Serializer):
    version = serializers.CharField(max_length=160)
    action = serializers.ChoiceField(choices=["preview", "extract", "check"])
    fingerprint = serializers.CharField(required=False, max_length=64)
    selection = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=23),
                                      required=False, max_length=24)


class IntelligentView(AdminPrivateResponseMixin, APIView):
    permission_classes = [IsLibraryAdmin, CanEditMetadata, CanRunEnrichment]

    @extend_schema(request=Request, responses=OpenApiTypes.OBJECT)
    @capture.record("edition")
    def post(self, request, edition_id):
        actor = actor_for(request)
        serializer = Request(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        capture.accepted(actor, data, edition_id=str(edition_id))
        edition = get_object_or_404(Edition.objects.select_related("work"), pk=edition_id)
        if workspace_edit_version(edition) != data["version"]:
            return Response({"detail":"书目或人工锁有变化，请刷新后核对。"},status=409)
        assets = list(edition.assets.filter(kind="normalized",status="ready",validation_status="valid",
                                           is_current=True).order_by("id")[:2])
        if len(assets) != 1 or assets[0].access_status in ("private", "restricted"):
            return Response({"detail":"只处理当前唯一可核对、非私密的阅读文件。"},status=409)
        asset = assets[0]
        capture.bind_file(asset)
        rows = fragments(asset.pages.filter(index__lte=6).order_by("index").values_list("index","text"))
        source = [str(asset.pk), asset.sha256, str(asset.text_revision)]
        tag = hashlib.sha256(pack([source, data["version"], rows])).hexdigest()
        if data["action"] != "preview" and tag != data.get("fingerprint"):
            return Response({"detail":"来源或页文已变化，请重新提取。"},status=409)
        protected = set(edition.field_decisions.filter(status__in=["confirmed","conflict","not_applicable"]).values_list("field_name",flat=True))
        allowed = {r["name"] for r in state(edition,actor) if r["can_edit"] and not r["locks"]
                   and r["value"] in ("", None)} & FIELDS - protected
        suggestions, notes = local(rows)
        info = "仅在本机筛选书目行。请核对出处后再选择发送。"
        if data["action"] == "extract" and allowed & REMOTE:
            ids = sorted(set(data.get("selection", [])))
            if not ids or ids[-1] >= len(rows):
                return Response({"detail":"请选择当前材料中的书目行。"},status=400)
            from .services.intelligent_sources import asset_for, public_file
            checked = asset_for(edition)
            if not checked or checked.pk != asset.pk or not public_file(checked):
                return Response({"detail":"这份文件仅可在馆内核对。请选择本机提取。"}, status=403)
            ids = model_rows(rows, ids)
            try:
                if ids:
                    # Edits invalidate the UI selection, but a fresh authorized selection of
                    # the same lines on the same PDF text revision can reuse grounded values.
                    extra, info = analyze([rows[i] for i in ids], str(actor.pk), source)
                    suggestions.update({name:[ids[n], v] for name,(n,v) in extra.items()})
                else:
                    info = "所选行只含日期或 ISBN，已在本机核对，未调用模型。"
            except BudgetUnavailable as exc:
                info = str(exc)
            except Exception:
                info = "云端未返回可核对的结果。保留本机校验和人工录入，不自动重试。"
        try:
            remaining = budget.status(str(actor.pk))["calls"] if configured() else 0
        except (BudgetUnavailable,OSError,TypeError,ValueError,KeyError):
            remaining = 0
        return Response({"owner_id":str(actor.pk),"edition":str(edition_id),"fingerprint":tag,
                         "lines":rows,"notes":notes,"info":info,"remaining":remaining,
                         "available":bool(allowed & REMOTE) and configured(),
                         "allowed":sorted(allowed),
                         "fields":[{"field":k,"value":v,"line":n} for k,(n,v) in sorted(suggestions.items()) if k in allowed]})

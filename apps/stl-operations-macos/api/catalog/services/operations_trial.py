"""The independent compilation databases, accessed only through the native owner's session."""

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

ARTICLE = "251cbb15-561c-5c58-a0a6-b6513f59bc54"
NAMES = {"trial": "stl_candidate_58", "article": "stl_pair_1129_before"}
READ = {
    "run",
    "runArtifacts",
    "artifact",
    "artifactBody",
    "agentPacket",
    "bookRuns",
    "changeset",
    "suggestion",
    "suggestionData",
    "anchor",
}
KINDS = {
    "wikiSuggestions": "wiki_patch",
    "claimSuggestions": "assertion",
    "entitySuggestions": "entity",
    "aliasSuggestions": "alias",
}
WRITES = {"retryAsAgent", "stageResult", "resumeRun", "cancelRun"}


def exchange(data, actor, records):
    from common.capabilities import Capability, has_capability
    from rest_framework.exceptions import PermissionDenied, ValidationError
    from catalog.services.editorial_issues import EditConflict
    from django.http import Http404
    from catalog.services import operations_knowledge as k

    if not has_capability(actor, Capability.MANAGE_SEMANTIC_INDEX):
        raise PermissionDenied
    op = data.get("op", "desk")
    name = data.get("route", "") if op == "desk" else data.get("name", "")
    realm, _, route = name.partition(".")
    if name == "candidate":
        realm, route = "trial", "books"
    if realm not in NAMES or (
        op != "desk" and (op != "deskCommand" or realm != "trial" or route not in WRITES)
    ):
        raise PermissionDenied
    try:
        cfg = json.loads((Path(records) / "candidate.json").read_text())
        dbname = NAMES[realm]
        env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
        env.update(
            DATABASE_URL=f"postgresql://{quote(cfg['role'], safe='')}@127.0.0.1:{int(cfg['port'])}/{dbname}",
            DJANGO_SETTINGS_MODULE="config.settings",
            DJANGO_DEBUG="false",
            CELERY_TASK_ALWAYS_EAGER="true",
            CELERY_BROKER_URL="memory://",
            CELERY_RESULT_BACKEND="cache+memory://",
            PGCONNECT_TIMEOUT="3",
            PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=20000",
            STL_EXECUTOR_KIND="mac_native",
        )
        message = dict(
            data=data,
            op=op,
            realm=realm,
            route=route,
            actor=str(actor.pk),
            email=actor.email,
            role=actor.role,
            directory=cfg["directory"],
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "catalog.services.operations_trial"],
            cwd=Path(__file__).resolve().parents[2],
            env=env,
            input=json.dumps(message),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=110 if op == "deskCommand" else 25,
        )
        resp = json.loads(proc.stdout)
    except (OSError, KeyError, ValueError, subprocess.TimeoutExpired):
        resp = {"code": 503}
    if "value" in resp:
        return resp["value"]
    code = resp.get("code", 503)
    if code == 403:
        raise PermissionDenied
    if code == 404:
        raise Http404
    if code == 409:
        raise EditConflict(resp.get("error", "试验任务已更新，请刷新。"))
    if code == 400:
        raise ValidationError(resp.get("error", "请核对试验任务的范围和状态。"))
    if op == "desk" and route == "books":
        return k.board(
            "独立编纂试验库",
            "未能读取逐书记录。可刷新连接，或打开最近的历史核验。",
            groups=[
                k.group(
                    "历史核验",
                    [
                        k.row("逐书停用记录", link=k.target("report", "pause")),
                        k.row("文章 Wiki 核验", link=k.target("report", "wiki")),
                    ],
                )
            ],
        )
    from rest_framework.exceptions import APIException

    exc = APIException("未能读取试验库，请刷新并核对任务记录。")
    exc.status_code = 503
    raise exc


def unattended(run):
    from datetime import timedelta
    from django.utils import timezone

    # Older experiments can retain a running flag without ever owning an executor demand.
    return (
        run.status == "running"
        and run.demand_id is None
        and run.updated_at < timezone.now() - timedelta(days=1)
    )


def recorded_state(run):
    from catalog.services.operations_knowledge import status

    return "运行记录待核对" if unattended(run) else status(run.status)


def books(d):
    from catalog import models as m
    from catalog.services import operations_knowledge as k, operations_compilation as comp
    from django.db.models import Q, Count, OuterRef, Subquery

    runs = m.CurationRun.objects.filter(edition_id=OuterRef("pk")).order_by("-created_at", "-pk")
    qs = m.Edition.objects.filter(
        Q(pk__in=m.KnowledgeCompilation.objects.values("edition"))
        | Q(pk__in=m.CurationRun.objects.values("edition"))
    ).select_related("work")
    count = qs.count()
    qs = qs.annotate(last_run=Subquery(runs.values("pk")[:1]))
    if d["query"]:
        qs = qs.filter(work__title__icontains=d["query"])
    if d["filter"] == "failed":
        qs = qs.filter(pk__in=m.CurationRun.objects.filter(status="failed").values("edition"))
    if d["filter"] in {"unattended", "waiting", "latest_failed", "canceled"}:
        from datetime import timedelta
        from django.utils import timezone
        if d["filter"] == "unattended":
            latest = m.CurationRun.objects.filter(status="running", demand_id=None,
                updated_at__lt=timezone.now()-timedelta(days=1))
        else:
            latest = m.CurationRun.objects.filter(status="failed" if d["filter"] == "latest_failed" else d["filter"])
        qs = qs.filter(last_run__in=latest.values("pk"))
    total, page, subset = k.section(qs.order_by("work__title", "pk"), d["page"])
    subset = list(subset)
    recent = m.CurationRun.objects.filter(pk__in=[e.last_run for e in subset if e.last_run]).in_bulk()
    counts = dict(
        m.CurationArtifact.objects.filter(run__edition_id__in=[e.pk for e in subset], status="succeeded")
        .order_by()
        .values_list("run__edition_id")
        .annotate(n=Count("pk"))
    )
    rows = []
    for ed in subset:
        r = recent.get(ed.last_run)
        note = (comp.stage(r.stage) + " · " + comp.progress(r)) if r else "尚无编纂任务"
        rows.append(
            k.row(
                ed.work.title,
                f"{note} · 历次有产出的阶段记录 {counts.get(ed.pk, 0):,} 份",
                badge=recorded_state(r) if r else "",
                link=k.target("book", ed.pk),
            )
        )
    return k.board(
        "独立编纂试验库",
        "按书查看最近任务和历次成果。订阅关闭的书仍保留已有记录。",
        metrics=[
            k.metric("书目版本", count),
            k.metric("启用订阅", m.KnowledgeCompilation.objects.filter(enabled=True).count()),
            k.metric("失败任务", m.CurationRun.objects.filter(status="failed").count()),
        ],
        search="搜索试验书名",
        filters=[k.metric("全部书目", ""), k.metric("运行记录待核对", "unattended"),
                 k.metric("最近一次失败", "latest_failed"), k.metric("等待计算", "waiting"),
                 k.metric("最近一次取消", "canceled"), k.metric("有过失败任务", "failed")],
        groups=[
            k.group(
                "文章试验",
                [
                    k.row(
                        "八页文章的 Wiki 与原文",
                        "查看该次试验保存的陈述、修改建议和阶段产物",
                        link=k.target("article.run", ARTICLE),
                    )
                ],
            ),
            k.group("逐书编纂", rows),
        ],
        total=total,
        page=page,
    )


def book(d, user):
    from catalog import models as m
    from catalog.services import operations_knowledge as k, operations_compilation as comp
    from django.shortcuts import get_object_or_404

    ed = get_object_or_404(m.Edition.objects.select_related("work"), pk=d["key"])
    runs = m.CurationRun.objects.filter(edition=ed).select_related("work").order_by("-created_at", "-pk")
    artifacts = m.CurationArtifact.objects.filter(run__edition=ed)
    sub = m.KnowledgeCompilation.objects.filter(edition=ed).first()
    latest = runs.first()
    rows = [k.row("自动编纂", "已启用" if sub and sub.enabled else "已关闭" if sub else "尚无订阅")]
    if latest:
        k.require_revision_access(latest.document_revision, user, editorial=True)
        rows.extend(
            [
                k.row(
                    "最近任务",
                    comp.scope_label(latest.scope),
                    badge=recorded_state(latest),
                    link=k.target("run", latest.pk),
                ),
                k.row("记录停留的阶段", comp.stage(latest.stage) + " · " + comp.progress(latest)),
                k.row("最后更新", k.moment(latest.updated_at)),
            ]
        )
    failed = runs.filter(status__in=["failed", "partial"]).first()
    if failed:
        rows.append(
            k.row(
                "最近未完成的任务",
                comp.stage(failed.stage),
                badge=k.status(failed.status),
                link=k.target("run", failed.pk),
            )
        )
    more = [
        k.row("历次编纂任务", link=k.target("bookRuns", ed.pk)),
        k.row("所有阶段产物", link=k.target("bookArtifacts", ed.pk)),
    ]
    changes = m.ChangeSet.objects.filter(run__edition=ed).order_by("-created_at")
    return k.board(
        ed.work.title,
        "独立试验库 · 当前记录",
        metrics=[
            k.metric("历次任务", runs.count()),
            k.metric("有产出的阶段记录", artifacts.filter(status="succeeded").count()),
            k.metric("失败阶段记录", artifacts.filter(status="failed").count()),
        ],
        groups=[
            k.group("编纂进度", rows),
            k.group("本书记录", more),
            k.group(
                "审核批次",
                [
                    k.row(
                        k.moment(s.created_at), badge=k.status(s.status), link=k.target("changeset", s.pk)
                    )
                    for s in changes
                ],
            ),
        ],
    )


def scope_article(route, key):
    from catalog import models as m
    from django.http import Http404

    run = m.CurationRun.objects.get(pk=ARTICLE)
    if route in ("run", "runArtifacts"):
        allowed = key.split("/")[0] == ARTICLE
    elif route in ("artifact", "artifactBody", "agentPacket"):
        allowed = run.artifacts.filter(pk=key).exists()
    elif route == "changeset" or route in KINDS:
        allowed = m.ChangeSet.objects.filter(pk=key, run=run).exists()
    elif route in ("suggestion", "suggestionData"):
        allowed = m.ChangeItem.objects.filter(pk=key, changeset__run=run).exists()
    elif route == "anchor":
        allowed = m.EvidenceAnchor.objects.filter(
            pk=key, document_revision_id=run.document_revision_id
        ).exists()
    else:
        allowed = False
    if not allowed:
        raise Http404


def view(d, user, realm):
    from catalog import models as m
    from catalog.services import operations_knowledge as k, operations_compilation as comp
    from django.http import Http404

    route = d["route"]
    if realm == "article":
        scope_article(route, d["key"])
    if route == "books":
        b = books(d)
    elif route == "book":
        b = book(d, user)
    elif route == "bookArtifacts":
        b = comp.desk({**d, "route": "artifacts", "trial_edition": d["key"]}, user)
    elif route in KINDS:
        b = comp.outputs({**d, "route": "changeset", "trial_kind": KINDS[route]}, user)
        b["title"] = k.KINDS[KINDS[route]] + "建议"
    elif route in {"changeset", "suggestion", "suggestionData", "anchor"}:
        b = comp.outputs(d, user)
    elif route in READ:
        b = comp.desk(d, user)
    else:
        raise Http404
    if route == "run":
        r = m.CurationRun.objects.get(pk=d["key"])
        if realm == "article":
            b["title"] = "八页文章的编纂记录"
        if hasattr(r, "changeset"):
            from django.db.models import Count

            counts = dict(r.changeset.items.order_by().values_list("kind").annotate(n=Count("pk")))
            b["groups"].insert(
                1,
                k.group(
                    "编纂建议",
                    [
                        k.row(k.KINDS[kind], badge=str(counts[kind]), link=k.target(rt, r.changeset.pk))
                        for rt, kind in KINDS.items()
                        if counts.get(kind)
                    ],
                ),
            )
        if unattended(r):
            b["note"] = "运行记录待核对"
            b["groups"][0]["rows"].append(
                k.row("执行情况", "任务仍标为运行中，超过一天没有更新，也没有关联的执行器领取记录。")
            )
            if realm == "trial":
                b["actions"].append(
                    k.action(
                        "retryAsAgent",
                        "调整范围后重试",
                        "保留原任务，按所选页码另开一次交互编纂。",
                        r.pk,
                        r.version,
                    )
                )
        if r.execution_mode != "agent":
            b["actions"] = [a for a in b["actions"] if a["name"] == "retryAsAgent"]
    if realm == "article" and route == "changeset":
        b["title"] = "八页文章的审核建议"
    permitted = READ | set(KINDS) | {"book", "bookArtifacts"}
    for g in b["groups"]:
        kept = []
        for row in g["rows"]:
            link = row["link"]
            if link and link["route"] == "article.run" and route == "books":
                pass
            elif link:
                if link["route"] == "edition" and realm == "trial":
                    link["route"] = "book"
                    row["title"] = "本书的试验记录"
                if link["route"] not in permitted:
                    continue
                if realm == "article" and link["route"] in {"book", "bookRuns", "bookArtifacts"}:
                    continue
                link["route"] = realm + "." + link["route"]
            kept.append(row)
        g["rows"] = kept
    b["actions"] = [
        {**a, "name": "trial." + a["name"]}
        for a in b["actions"]
        if realm == "trial" and a["name"] in WRITES
    ]
    if route not in ("books", "book"):
        b["note"] = ("八页文章试验" if realm == "article" else "独立编纂试验库") + (
            " · " + b["note"] if b["note"] else ""
        )
    return b


def handle(msg):
    from django.db import connection
    from django.contrib.auth import get_user_model
    from django.shortcuts import get_object_or_404
    from rest_framework.exceptions import PermissionDenied, ValidationError
    from catalog.services import operations_desk as desk
    from catalog.services.knowledge_core import require_editor
    from catalog import models as m
    from common.capabilities import Capability, has_capability

    realm, route = msg["realm"], msg["route"]
    with connection.cursor() as cur:
        cur.execute(
            "select current_database(), inet_server_port(), current_setting('data_directory'), current_setting('transaction_read_only'), pg_is_in_recovery()"
        )
        name, port, directory, mode, standby = cur.fetchone()
        if (
            name != NAMES[realm]
            or str(port) != str(connection.settings_dict["PORT"])
            or Path(directory).resolve() != Path(msg["directory"]).resolve()
            or mode != "on"
        ):
            raise PermissionDenied
    if realm == "article":
        # The frozen article experiment used pseudonyms. Its evidence ACL uses the
        # authenticated formal identity; no archived account is impersonated.
        if msg["op"] != "desk":
            raise PermissionDenied
        user = get_user_model()(email=msg["email"], role=msg["role"], is_active=True)
    else:
        user = get_object_or_404(
            get_user_model(), pk=msg["actor"], email__iexact=msg["email"], is_active=True
        )
    require_editor(user)
    data = msg["data"]
    if msg["op"] == "desk":
        return view(
            dict(
                route=route,
                key=str(data.get("key", ""))[:160],
                filter=str(data.get("filter", ""))[:40],
                query=str(data.get("query", "")).strip()[:180],
                page=max(1, min(100000, int(data.get("page", 1)))),
            ),
            user,
            realm,
        )
    if (
        realm != "trial"
        or msg["op"] != "deskCommand"
        or route not in WRITES
        or standby
        or not has_capability(user, Capability.RETRY_JOBS)
    ):
        raise PermissionDenied
    if (
        route in ("resumeRun", "cancelRun")
        and not m.CurationRun.objects.filter(pk=data["key"], execution_mode="agent").exists()
    ):
        raise PermissionDenied
    if route == "retryAsAgent":
        s = (data.get("options") or {}).get("scope")
        if s is None:
            s = get_object_or_404(m.CurationRun, pk=data["key"]).scope
        if not isinstance(s, dict):
            raise ValidationError("请核对处理范围。")
        data = {**data, "options": {"scope": {k: s[k] for k in ("mode", "start", "end") if k in s}}}
    with connection.cursor() as cur:
        cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE")
    result = desk.command({**data, "name": route}, user, trial_retry=True)
    return {**result, "link": {**result["link"], "route": "trial." + result["link"]["route"]}}


if __name__ == "__main__":
    import django

    django.setup()
    from django.http import Http404
    from django.core.exceptions import ValidationError as ModelError
    from rest_framework.exceptions import PermissionDenied, ValidationError
    from catalog.services.editorial_issues import EditConflict

    try:
        reply = {"value": handle(json.load(sys.stdin))}
    except Http404:
        reply = {"code": 404}
    except PermissionDenied:
        reply = {"code": 403}
    except EditConflict:
        reply = {"code": 409}
    except (ModelError, ValidationError, ValueError, KeyError) as e:
        detail = getattr(e, "detail", None)
        reply = {
            "code": 400,
            "error": str(detail[0])[:240]
            if isinstance(detail, list) and detail
            else "处理范围或记录编号无效。",
        }
    except Exception:
        reply = {"code": 503}
    print(json.dumps(reply, ensure_ascii=False))

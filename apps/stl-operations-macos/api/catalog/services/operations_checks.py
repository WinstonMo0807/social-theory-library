"""On-demand probes and local, dated verification reports used by the native desk."""

import json
from pathlib import Path
from time import monotonic

from django.http import Http404
from django.shortcuts import get_object_or_404
from catalog.discovery_index_models import DiscoveryDocument
from catalog.services.discovery_inference import (
    embed_texts,
    inference_health,
    DiscoveryInferenceError,
)
from catalog.services.discovery_projection import (
    active_generation,
    DiscoveryIndexError,
    meili,
)
from catalog.services.operations_knowledge import (
    SIZE,
    board,
    group,
    metric,
    row,
    target,
    require_revision_access,
    source_header,
    source_queryset,
    viewer_access_statuses,
)


from catalog.services.operations_report_files import REPORTS


def keyword_hits(gen, header, phrase, limit=10):
    """Exact original text in page order, then the engine's normal lexical results."""
    from django.db.models import IntegerField
    from django.db.models.fields.json import KeyTextTransform
    from django.db.models.functions import Cast

    uid = f"/indexes/{gen.uid}"
    scope, revision = header["scope_token"], header["source_revision"]
    ordinary = meili(
        "POST",
        uid + "/search",
        {
            "q": phrase,
            "limit": limit,
            "filter": ['channel = "passages"', "scope_token = " + json.dumps(scope)],
            "attributesToRetrieve": ["id", "source_revision"],
            "attributesToSearchOn": ["normalized_text"],
        },
        timeout=6,
    )["hits"]
    exact = (
        DiscoveryDocument.objects.filter(
            generation=gen,
            channel="passages",
            scope_token=scope,
            source_revision=revision,
            keyword_ready=True,
            text__contains=phrase,
        )
        .annotate(pdf_order=Cast(KeyTextTransform("page_index", "payload"), IntegerField()))
        .order_by("pdf_order", "start_offset", "pk")
        .values_list("pk", "normalized_text")[:limit]
    )
    ordered = {str(pk): normalized for pk, normalized in exact}
    hits = {}
    if ordered:
        # Fetch by candidates found from the query alone. Exclude missing or stale engine documents.
        stored = meili(
            "POST",
            uid + "/documents/fetch",
            {
                "ids": list(ordered),
                "fields": ["id", "source_revision", "scope_token", "channel", "normalized_text"],
            },
            timeout=6,
        )["results"]
        live = {
            x["id"]
            for x in stored
            if x.get("channel") == "passages"
            and x.get("scope_token") == scope
            and x.get("source_revision") == revision
            and x.get("normalized_text") == ordered.get(x["id"])
        }
        for key in ordered:
            if key in live:
                hits[key] = {"id": key, "source_revision": revision}
    for x in ordinary:
        if x.get("source_revision") == revision:
            hits.setdefault(x["id"], x)
    return list(hits.values())[:limit]


def probe(data, user):
    ed = get_object_or_404(
        source_queryset("edition", viewer_access_statuses(authenticated=True, staff=True)),
        pk=data["key"],
    )
    rev = ed.active_catalog_revision.document_revision
    require_revision_access(rev, user, editorial=True)
    h = source_header("edition", ed)
    gen = active_generation()
    query = data["query"]
    rows = []
    vector = data["filter"] == "vector"
    title = "实测向量检索" if vector else "实测关键词检索"
    options = [metric("关键词", "keyword"), metric("向量", "vector")]

    def view(note, **kw):
        return board(title, note, search="输入要在本书查找的内容", filters=options, **kw)

    if query and gen:
        start = monotonic()
        try:
            payload = {
                "q": query,
                "limit": 10,
                "filter": [
                    'channel = "passages"',
                    "scope_token = " + json.dumps(h["scope_token"]),
                ],
                "attributesToRetrieve": ["id", "source_revision"],
                "attributesToSearchOn": ["normalized_text"],
            }
            if vector:
                artifact = gen.config_snapshot.get("embedding_artifact")
                if not artifact:
                    return view("当前索引没有登记可用的向量模型。")
                embedding = embed_texts(
                    [query],
                    kind="query",
                    expected_artifact=artifact,
                    expected_dimensions=gen.dimensions or gen.config_snapshot.get("dimensions"),
                )
                payload.update(
                    q="",
                    vector=embedding["vectors"][0],
                    hybrid={"embedder": "discovery", "semanticRatio": 1.0},
                )
                response = meili("POST", f"/indexes/{gen.uid}/search", payload, timeout=6)
            else:
                response = {"hits": keyword_hits(gen, h, query)}
        except DiscoveryInferenceError:
            return view("未取得查询向量，请检查编码服务。")
        except DiscoveryIndexError:
            return view("检索服务暂时没有响应。可以稍后重试。")
        ids = [
            hit["id"]
            for hit in response.get("hits", [])
            if hit.get("source_revision") == h["source_revision"]
        ]
        docs = DiscoveryDocument.objects.filter(
            pk__in=ids,
            generation=gen,
            document_revision=rev,
            source_type="edition",
            source_revision=h["source_revision"],
            source_id=ed.pk,
            keyword_ready=True,
            channel="passages",
        ).in_bulk()
        for key in ids:
            doc = next((d for pk, d in docs.items() if str(pk) == str(key)), None)
            if doc:
                p = doc.payload.get("pdf_page") or doc.payload.get("page_index")
                rows.append(
                    row(
                        f"PDF 第 {p} 页" if p else "页码待核对",
                        doc.text[:340],
                        link=target("passage", doc.pk),
                    )
                )
        return view(
            ed.work.title
            + " · "
            + query
            + ("" if vector else " · 原句匹配按页码排列，其余按关键词相关度排列。"),
            metrics=[
                metric("返回并核实的片段", len(rows)),
                metric("查询耗时", f"{(monotonic() - start) * 1000:.0f} 毫秒"),
            ],
            groups=[group("本书匹配的片段", rows, "检索引擎没有返回可在当前修订核实的片段。")],
        )
    return view(
        ed.work.title,
        groups=[
            group(
                "检索范围",
                [
                    row(
                        "当前书目修订",
                        "输入原书中的字词，直接查询检索引擎。结果可打开对应原页。"
                        if gen
                        else "书库尚无生效索引。",
                    )
                ],
            )
        ],
    )


def engines():
    gen = active_generation()
    rows = []
    if gen:
        try:
            stats = meili("GET", f"/indexes/{gen.uid}/stats", timeout=4)
            rows.append(
                row(
                    "Meilisearch",
                    gen.uid,
                    badge="正在写入" if stats.get("isIndexing") else "可读取",
                )
            )
            if "numberOfDocuments" in stats:
                rows.append(
                    row(
                        "引擎内文档",
                        "包括书目片段和馆方条目",
                        badge=f"{stats['numberOfDocuments']:,}",
                    )
                )
        except DiscoveryIndexError:
            rows.append(row("Meilisearch", "未取得当前索引的统计。", badge="未连通"))
    else:
        rows.append(row("Meilisearch", "书库没有选定生效索引。"))
    try:
        health = inference_health(allow_unready=True)
        for k, name in [("embedding", "向量编码"), ("reranker", "结果重排")]:
            part = health.get("models", {}).get(k) or {}
            rows.append(
                row(
                    name,
                    "据推理服务本次启动后的健康报告",
                    badge="已有推理记录" if part.get("inference_completed") else "尚无执行记录",
                )
            )
    except DiscoveryInferenceError:
        rows.append(row("编码与重排", "无法读取推理服务的健康报告。", badge="未连通"))
    return board("检索服务实测", "即时读取服务状态。", groups=[group("服务读数", rows)])


FIELDS = {
    "tested": "抽查版本",
    "passed": "同一片段进入前十",
    "needs_review": "需核对版本",
    "matched_editions": "匹配版本",
    "pages_verified": "核验原页",
    "keyword_searches_verified": "核验书内查询",
    "dimensions": "向量维数",
    "expected": "应有片段",
    "external": "引擎实存片段",
    "keyword": "关键词片段",
    "vector": "向量片段",
    "source_pages": "原文页数",
    "semantic_holds": "待核实语义",
    "checked_assertions": "核对陈述",
    "checked_exact_source_segments": "核对原文片段",
    "wiki_draft_patches": "Wiki 修改建议",
    "checked_wiki_to_claim_links": "核对引用关系",
    "confirmed_publications": "确认发布",
    "enabled_after": "停用后仍启用",
    "stored_receipts": "保留记录",
    "pending_deep_demands": "仍在排队",
    "catalog": "测试版本",
    "verified": "核验通过",
}


def report(data, paths):
    if data["route"] == "reports":
        return board(
            "检测记录",
            "本次服务读数和历次核验分别查看。",
            groups=[
                group(
                    "当前服务",
                    [
                        row(
                            "逐书检索抽查",
                            "每个上架版本核对一处原句，可随时暂停",
                            link=target("collectionCheck"),
                        ),
                        row("编码、重排与检索引擎", link=target("engines")),
                        row(
                            "独立编纂试验库",
                            "书库所有者可查看实时统计",
                            link=target("candidate"),
                        ),
                    ],
                ),
                group(
                    "本机保存的核验报告",
                    [
                        row(
                            title,
                            file[-8:-4] + "-" + file[-4:-2] + "-" + file[-2:] + " 归档",
                            badge=env,
                            link=target("report", key),
                        )
                        for key, (title, file, env) in REPORTS.items()
                    ],
                ),
            ],
        )
    key = data["key"].split("/")[0]
    if key not in REPORTS:
        raise Http404
    title, filename, env = REPORTS[key]
    path = Path(paths["audit"]) / (filename + ".json")
    try:
        datafile = json.loads(path.read_text())
    except (OSError, ValueError):
        return board(
            title,
            "本机无法读取这份核验报告。",
            groups=[group("报告文件", [row("", path.name)])],
        )
    obj = datafile
    items = (
        obj.get("results")
        or obj.get("items")
        or obj.get("rows")
        or obj.get("records")
        or list((obj.get("sources") or {}).values())
    )
    if data["route"] == "reportItem":
        from catalog.services.operations_compilation import raw_board

        n = int(data["key"].split("/")[1])
        if n < 0 or n >= len(items):
            raise Http404
        if key in {"desktop", "retest"}:
            x = items[n]
            return board(
                x["title"],
                x["note"],
                groups=[
                    group(
                        "抽查记录",
                        [
                            row("查询词", x.get("query") or "未记录"),
                            row("正文修订", x["revision"]),
                            *(
                                [
                                    row("原分词排名", str(x.get("engine_rank") or "没有返回")),
                                    row("逐字相同的片段", str(x.get("exact_occurrences", ""))),
                                    row("修复后排名", str(x.get("rank") or "未命中")),
                                ]
                                if key == "retest"
                                else []
                            ),
                            row(
                                "查看当前片段和原页",
                                link=target("passage", x["passage"]),
                            ),
                        ]
                        if x.get("passage")
                        else [row("核验结果", x["note"])],
                    )
                ],
            )
        return raw_board("核验明细 · " + env, items[n], data["page"])
    measures = {**obj, **(obj.get("passage_totals") or {})}
    metrics = [
        metric(label, measures[k]) for k, label in FIELDS.items() if isinstance(measures.get(k), int)
    ]
    date = (
        obj.get("at")
        or obj.get("observed_at")
        or obj.get("finished")
        or obj.get("time")
        or obj.get("started")
        or ""
    )
    indexed = list(enumerate(items))
    if data["query"]:
        indexed = [
            (i, v)
            for i, v in indexed
            if data["query"].casefold()
            in str(v.get("title") or v.get("id") or v.get("edition") or "").casefold()
        ]
    if key in {"desktop", "retest"} and data["filter"] == "issues":
        indexed = [(i, v) for i, v in indexed if v.get("state") != "passed"]
    if key == "retest" and data["filter"] == "previous":
        indexed = [(i, v) for i, v in indexed if v.get("previous_rank") is None]
    page = min(data["page"], max(1, (len(indexed) + SIZE - 1) // SIZE))
    rows = []
    for i, v in indexed[(page - 1) * SIZE : page * SIZE]:
        label = v.get("title") or v.get("id") or v.get("edition") or f"记录 {i + 1}"
        note = v.get("version") or (
            "关键词 {:,} · 向量 {:,}".format(v["keyword"], v["vector"])
            if "keyword" in v and "vector" in v
            else ""
        )
        rows.append(row(label, v.get("note") or note, link=target("reportItem", f"{key}/{i}")))
    groups = [group("检测来源", [row(env, path.name), row("记录时间", str(date))])]
    if items:
        groups.append(group("逐项结果", rows))
    if key == "wiki":
        groups.append(
            group(
                "审核状态",
                [
                    row("待审核", badge=str(obj.get("decisions", {}).get("pending", 0))),
                    row("原文与建议", "片段核验和待审建议保留在试验库。"),
                ],
            )
        )
    return board(
        title,
        "历史机器核验记录",
        metrics=metrics,
        groups=groups,
        page=page,
        total=len(indexed),
        search="搜索核验记录" if items else "",
        filters=(
            [metric("全部", ""), metric("上次未命中", "previous"), metric("本次需核对", "issues")]
            if key == "retest"
            else [metric("全部", ""), metric("需核对", "issues")]
            if key == "desktop"
            else []
        ),
    )

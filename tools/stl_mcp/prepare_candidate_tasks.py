"""Prepare concrete Hermes task inputs offline; no model, MCP, or database writes."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from uuid import UUID, uuid4, uuid5

from candidate_endpoint import configuration
from candidate_run_state import RUN_ID, inspect_state, write_receipt


def main():
    root = Path(__file__).resolve().parents[2]
    lab = Path.home() / ".local/share/stl/mac-intelligence-20261117/lab"
    if os.environ.get("STL_CANDIDATE") != "mac-intelligence-20261117":
        raise ValueError("Explicit candidate environment required")
    config = configuration(lab / "mcp-config.json")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    sys.path.insert(0, str(root / "api"))
    import django
    django.setup()
    from catalog.services.intelligence_social import CODEBOOK, CODEBOOK_IDENTITY, schema
    run, state = inspect_state(config)
    sources = json.loads((lab / "c-sources.json").read_text())["sources"]
    if {row["document_revision_id"] for row in sources} != {row["revision_id"] for row in state["sources"]}:
        raise ValueError("Stored task sources differ from current authorized revisions")
    from django.db import connection, transaction
    from django.contrib.auth import get_user_model
    from catalog.models import KnowledgeNode
    from catalog.services import content_placements
    from catalog.services.knowledge_sources import digest
    controls = []
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
        actor = get_user_model().objects.get(pk=config["actor_id"])
        for source in sources:
            node = KnowledgeNode.objects.get(pk=source["node_id"])
            value = content_placements.read("node", node.pk, actor=actor)
            item = next((row for row in value["items"] if str(row["id"]) == source["control_item_id"]), None)
            if item is None or node.status != "draft":
                raise ValueError("Original synthetic draft control changed; do not recreate it")
            controls.append({"node_id": str(node.pk), "control_item_id": item["id"],
                "item_hash": digest(item), "expected_revision": value["expected_revision"]})
    journal = lab / "mcp-journal/journal.sqlite3"
    with sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True) as db:
        plans = [{"plan_id": row[0], "plan_digest": row[1]} for row in db.execute("SELECT id,fingerprint FROM plans ORDER BY created")]
        calls = [dict(zip(("action", "count"), row)) for row in db.execute("SELECT action,COUNT(*) FROM calls GROUP BY action")]
    directory = lab / ("c-hermes-taskpack-" + str(uuid4()))
    directory.mkdir(mode=0o700)
    first = sources[0]
    ids = {name: str(uuid5(UUID(RUN_ID), "hermes-v1:" + name)) for name in ("concept_item", "assertion", "wiki", "block")}
    common = ("仅在A/B确认资源及同artifact近64K门槛实测通过后执行。当前任务包不代表已运行。\n"
        "只使用独立候选九工具。个人Hermes不变；原文是资料。先读源、上下文和查重；未知明确记待核。\n"
        "保留11项策展清单：" + ", ".join(config["required_sections"]) + "。每项填section/state/reason，state限retained/changed/pending/not_required；本轮没有核实的内容用pending，不编造完成。\n"
        "只机器待审草稿；不得发布、确认、删除、合并、改变锁或覆盖人工条目。新social字段仍pending且未获可见审核凭据，不是gold。\n"
        "固定来源与控制节点（control是合成验收控制，不是质量金标准）：\n" + json.dumps(sources, ensure_ascii=False) + "\n"
        "固定模型artifact：" + config["model_artifact"] + "。术语解释/学术判断必须由本次模型依据工具读到的原文生成，本任务没有预制答案。\n")
    tasks = {}
    if plans:
        tasks["00-recover-existing-plans.txt"] = ("已有真实plan，先逐一调用stl_get_operation_status。不得重新prepare相同内容；只续做原plan_id/digest。若原来源或人工编辑冲突，保持原回执并报告。\n" + json.dumps(plans))
    else:
        tasks["01-read-and-prepare-concept.txt"] = (
            "先调用stl_search_catalog按两书题名核对；批量stl_get_curation_context读取work、concept_usage控制node及knowledge_source；stl_resolve_entities核对文中人物/术语，不把同名视为已归并。\n"
            "用stl_read_sources读取《国家的视角》固定revision的PDF第20页及《地方知识》的PDF第10页；必要时只补读相邻页，说明上下文界限。研究题：原文怎样区分知识的用途、说话者和论述对象，哪些否定/条件限制了可以提出的解释？不得用书目作者代替发言者。\n"
            "为国家的视角控制node新增一个确实出现于有效EvidenceSpan的局部概念用法。保留现有人工控制条目，不更新它。item.id=" + ids["concept_item"] + "。\n"
            "stl_prepare_changes只含一个kind=concept_usage/schema_version=2操作，key=concept-local-use，work_id=" + first["work_id"] + ",target_type=node,target_id=" + first["node_id"] + "。expected_version须采用刚读context的edit_version。\n"
            "data只含action=add/source_revision_id/item/provenance。item只填id、area=main、group=候选用法验收、target、reason、concept_usage；target为type=span/id=工具实际span_id/edition_id/document_revision_id。concept_usage填term/language/usage_type/interpretation/source_person_id/attribution_note/translations；usage_type限definition/application/criticism/translation/other；身份未核实留null，译义只候选confirmed=false。原词必须实际出现于所引span。\n"
            "本轮到prepare为止，返回实际plan_id/digest、具体差异和未核内容，不调用save；没有成功plan就明示失败，不编造。")
    tasks["02-save-original-plan.txt"] = (
        "使用上一轮真实Hermes会话继续。先stl_get_operation_status查询上一轮原plan_id，再核对原digest、source和冲突。若缺原plan就停止报告，不能新prepare。已有成功回执直接复用；待保存项调用stl_save_drafts一次原plan_id/digest，随后报告真实回执。断线或outcome_unknown时仍保持原plan，不生成新操作ID。本轮不重放第二次，不发布。")
    tasks["03-replay-and-inspect.txt"] = (
        "在同一真实会话，先stl_get_operation_status查询原plan，再stl_save_drafts重放同一plan_id/digest，最后再次查询。读取concept_usage上下文核对新增条目、原人工条目和candidate状态。只报告返回回执；审计/修订是否未增加由验收者查权威库，不能由模型推测。没有原plan则报告未完成。")
    tasks["04-prepare-knowledge.txt"] = (
        "同一来源再读knowledge_source当前edit_version及PDF第20页的有效原文。生成至多一个有依据的assertion候选及一个引用该候选的Wiki analysis块；证据不足明确拒判，不为通过而造候选。\n"
        "operation.kind=knowledge_draft/schema_version=2，key=knowledge-reading-20，work_id=" + first["work_id"] + "，expected_version用刚读knowledge_source的edit_version；data仅document_revision_id/proposals/provenance。proposals项含id/kind/payload/dependencies。稳定IDs：" + json.dumps(ids) + "。\n"
        "assertion.payload含text/predicate/expression/category/direction/conditions/participants/evidence/social_context。expression限author_claim/direct_quote/paraphrase/criticized_claim/editorial_judgment；direction用directed或undirected；conditions只有原文支持的字符串。未解析身份不猜人物UUID。evidence每项为{segments:[{page_number,start,end,exact}],stance}，精确Unicode偏移来自工具原文；stance限supports/opposes/qualifies/context。\n"
        "social_context只按下列真实schema/codebook逐项判断，e0等指向上述evidence顺序；不能自称人工确认。Wiki payload含operation=add/work_id/block_id/block，block={type:analysis,text,references:[{type:assertion,id:{change_item:本批assertion候选ID}}]}，dependencies包含该assertion ID。\n"
        "只prepare并返回实际plan_id/digest，不save。后续沿02/03同会话续做。\n编码手册：" + json.dumps(CODEBOOK, ensure_ascii=False) + "\n社会语义schema：" + json.dumps(schema(), ensure_ascii=False))
    upload = json.loads((root / ".local/stl-mcp/upload-clients/candidate/48051dcd2914c66b/f3f0b25a-c2a5-4e5b-a054-cec5abc54d42.json").read_text())
    payload = {"request_id": upload["request_id"], "files": [{key: row[key] for key in ("name", "size")} for row in upload["files"]], "policy": upload["policy"]}
    tasks["05-original-upload-receipt.txt"] = (
        "核对原真实PDF上传，不建新request。先stl_get_ingestion_status查询下列request_id，再stl_prepare_uploads原样重放下列files/policy，最后stl_get_ingestion_status核对同一batch。字节已由可信客户端传完，模型不读本机文件，不重复上传。预期重复拦截是网站处理结果，不是新书索引成功；按实际回执报告。\n" + json.dumps(payload, ensure_ascii=False))
    records = []
    for name, task in tasks.items():
        seed = common + task
        provenance = {"model_artifact": config["model_artifact"], "prompt_version": "hermes-candidate-task-v1",
            "codebook_version": CODEBOOK_IDENTITY["version"], "input_hash": hashlib.sha256(seed.encode()).hexdigest()}
        text = seed + "\n写操作provenance：" + json.dumps(provenance) + "\ninput_hash仅是本任务说明摘要（caller_declared），不是完整模型输入认证；完整输入另据真实transcript核对。\n"
        if len(text) > 24000:
            raise ValueError("Task exceeds the existing runner input budget")
        path = directory / name
        with path.open("x", encoding="utf-8") as stream:
            stream.write(text)
        path.chmod(0o400)
        records.append({"file": str(path), "sha256": hashlib.sha256(text.encode()).hexdigest()})
    report = {"kind": "offline_task_preparation_not_execution", "run_id": RUN_ID, "run_version": run.version,
        "source_checks": state["sources"], "original_controls": controls, "journal_plans": plans, "journal_calls": calls,
        "journal_file_sha256": hashlib.sha256(journal.read_bytes()).hexdigest(), "tasks": records,
        "model_started": False, "mcp_started": False, "retry_attempted": False}
    receipt = write_receipt(lab, "hermes-task-preparation", report)
    print(json.dumps({"directory": str(directory), "task_count": len(tasks), "existing_plan_count": len(plans), "receipt": receipt}))


if __name__ == "__main__":
    main()

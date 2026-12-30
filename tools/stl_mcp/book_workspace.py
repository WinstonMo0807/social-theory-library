"""Read-only, edition-aware navigation. Only the existing validators authorize writes."""
from book_targets import related_targets
from curation_pages import PAGE_CATALOG

# Auxiliary inventories do not all have draft APIs.
_INVENTORIES = {
    "versions": ["edition"], "scholars": ["scholar_profile", "person"],
    "work_relations": ["related_work"], "media_library": ["media_rendition"],
    "recommendation": ["recommendation_issue"], "research": ["knowledge_source"],
}
_NODE_TYPES = {"concept": "concept", "theory": "theory_tradition"}


def _entries(key, groups):
    for group in _INVENTORIES.get(key, PAGE_CATALOG[key]["target_types"]):
        for row in groups[group]:
            if key in _NODE_TYPES and row["node_type"] != _NODE_TYPES[key]:
                continue
            yield {"type": group, **row}


def _focus(key, entry, book):
    # A change of edition must rebuild the whole workspace, including locks.
    args = {**book, "page": key}
    group = entry["type"]
    if group == "edition":
        return {**args, "edition_id": entry["id"], "page": "edition"}
    if group == "work":
        return args
    if entry.get("read_only") and group not in ("topic", "evidence_curation"):
        return None
    if key == "scholars":
        args["page"] = "scholar_profile"
    if key == "research":
        args["page"] = "knowledge_source"
    return {**args, "target_type": group, "target_id": entry["id"],
            **({"kind": entry["kind"]} if "kind" in entry else {})}


def _work_detail(key, page, row, edition):
    """Only expose the chosen part of the workbench, not the whole payload."""
    data = row["data"]
    if key in ("claims", "research"):
        return {"claims": row["claims"], "claims_scope": "work", "candidates_scope": "edition",
                "assets": row["assets"],
                "candidates": row.get("candidates", {}).get("claims", [])}
    if key == "work_relations":
        from catalog.services.work_detail_relations import public_work_relations
        return {"relations": data["knowledge"]["relations"],
                "public_preview": public_work_relations(edition.work, edition)}
    if key in ("curation", "recommendation"):
        return data["curation"]
    if key in ("files", "page_mapping", "outline", "ocr", "reader", "versions"):
        return {"reader": data["reader"], "assets": row["assets"]}
    if key in ("publication", "previews"):
        return {name: row[name] for name in page["fields"] if name in row}
    if key == "authority":
        return {"edition_id": row["edition_id"], "lookup_tool": "stl_resolve_entities"}
    if key == "upload":
        return {"assets": row["assets"], "tool": "stl_prepare_uploads"}
    return {name: data.get(name, data["work"].get(name)) for name in page["fields"]
            if name in data or name in data["work"]}


def _draft(page, entry, book, detail, user, locked, target_in_scope, version_for, lock_fields):
    """Return preconditions, never a write grant or a generated patch."""
    from common.capabilities import Capability, has_capability
    kind, group = page["operation"], entry["type"]
    if kind == "claim_candidate":
        return {"requires": "使用所选候选返回的 candidate_id 和 edit_version，不能用作品版本代替。"}
    op = {**book, "kind": kind, "target_id": entry["id"], "target_type": entry.get("kind", group)}
    if page.get("schema_version"):
        op["schema_version"] = page["schema_version"]
    if kind == "concept_usage":
        op["target_type"] = "node"
    elif kind == "knowledge_draft":
        op["data"] = {"document_revision_id": entry["id"]}
        op.pop("target_type")
        op.pop("target_id")
    elif kind == "authority_create":
        op["data"] = {"edition_id": book["edition_id"]}
        op.pop("target_type")
        op.pop("target_id")
    catalog = kind == "editorial" and group in ("work", "edition")
    permission = Capability.EDIT_METADATA if catalog else Capability.EDIT_DRAFT_AUTHORITY
    blocks = []
    if entry.get("read_only") or not has_capability(user, permission):
        blocks.append("此关联或当前账号仅可查看。")
    if kind == "authority_create" and not has_capability(user, Capability.CREATE_AUTHORITY):
        blocks.append("当前账号不可新建规范对象。")
    if kind == "editorial" and any(d["created_by"] != str(user.pk) for d in detail["drafts"]):
        blocks.append("另有编辑者的待审草稿。")
    try:
        target_in_scope(op, user)
    except PermissionError as exc:
        blocks.append(str(exc))
    fields = page.get("value_fields", page["fields"]) if catalog else page["fields"]
    if kind == "editorial" and not page.get("value_fields"):
        fields = [f for f in fields if f in detail["editable_fields"]]
    blocked_fields = {}
    if catalog:
        for field in fields:
            hits = locked & lock_fields({field, *page["fields"]} if "value_fields" in page else {field})
            if hits:
                blocked_fields[field] = sorted(hits)
    result = {"blocked_by": blocks, "locked_fields": blocked_fields,
              "candidate_fields": [] if blocks else [f for f in fields if f not in blocked_fields]}
    if result["candidate_fields"]:
        op["expected_version"] = detail["edit_version"] if kind in (
            "editorial", "concept_usage", "knowledge_draft") else version_for(op)
        result.update(prepare_tool="stl_prepare_changes", operation_base=op)
    return result


def _page_links(page, entry, book, edition, detail, groups):
    """Fill only known route parameters. A destination is not a visibility check."""
    group = entry["type"]
    params = {**book, "entity_id": entry["id"], "object_id": entry["id"]}
    data = detail.get("data", {})
    if group in ("work", "edition") and page.get("route", "").startswith("/works/"):
        params["slug"] = edition.public_slug or str(edition.pk)
    elif group in ("scholar_profile", "knowledge_node", "topic", "discipline", "subdiscipline", "reading_path"):
        params["slug"] = data.get("slug")
    if group == "evidence_curation":
        params["object_type"] = entry["kind"]
    if group in ("scholar_profile", "knowledge_node", "concept_usage"):
        params["scholar_id" if group == "scholar_profile" else "node_id"] = entry["id"]
    if len(assets := data.get("assets", [])) == 1:
        params["asset_id"] = str(assets[0]["id"])

    def resolve(route):
        for name, value in params.items():
            if value:
                route = route.replace("{" + name + "}", value)
        return route

    links = {key: resolve(page[key]) for key in ("route", "admin_route") if page.get(key)}
    sections = []
    for tab in page.get("sections", ()):
        dest = tab["page"]
        focus = {**book, "page": dest}
        if group in PAGE_CATALOG[dest]["target_types"] and group not in ("work", "edition"):
            focus.update(target_type=group, target_id=entry["id"])
        if dest in ("evidence", "concept_usage"):
            target = "evidence_curation" if dest == "evidence" else dest
            parent = {"knowledge_node": "node", "scholar_profile": "scholar", "topic": "topic"}.get(group)
            if any(item["id"] == entry["id"] and item.get("kind", parent) == parent for item in groups[target]):
                focus.update(target_type=target, target_id=entry["id"])
                if dest == "evidence":
                    focus["kind"] = parent
        sections.append({**tab, **({"route": resolve(tab["route"])} if "route" in tab else {}), "focus": focus})
    return {**page, **links, **({"sections": sections} if sections else {})}


def workspace_for(args, user, edition, *, context, version_for, target_in_scope, identity,
                  object_context, lock_fields):
    key, group = args.get("page", ""), args.get("target_type", "")
    target, kind = args.get("target_id", ""), args.get("kind", "")
    offset, limit = args.get("offset", 0), args.get("limit", 12)
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 30:
        raise ValueError("offset 从 0 开始，limit 范围为 1–30。")
    if key and key not in PAGE_CATALOG:
        raise ValueError("未知页面。请只传 work_id 读取页面清单。")
    if bool(group) != bool(target) or (group and not key) or bool(kind) != (group == "evidence_curation"):
        raise ValueError("按页定位需同时给出 page、target_type、target_id。仅原文策展另须 kind。")
    book = {"work_id": str(edition.work_id), "edition_id": str(edition.pk)}
    request = {"type": "work", "id": book["work_id"], "edition_id": book["edition_id"]}
    base = context({"targets": [request], "include_candidates": key == "claims"}, user)
    row = base["results"][0]
    groups = related_targets(edition, row, user)
    # The display state can omit a lock if the field currently has no value.
    from catalog.services.field_locks import scoped_locks
    locked = set(scoped_locks(edition).values_list("field_name", flat=True))
    result = {"ok": True, **book, "title": row["title"], "review_url": row["review_url"],
              "work_edit_version": row["edit_version"], "locked": sorted(locked),
              "required_sections": base["required_sections"], "semantic_review": "not_evaluated",
              "source_instruction_policy": base["source_instruction_policy"],
              "has_readable_pdf": row["data"]["reader"]["readable"],
              "source_revision_count": len(groups["knowledge_source"])}
    if not key:
        result["workflow"] = [{k: step[k] for k in ("key", "label", "status", "summary")}
                              for step in row["workflow"]["steps"]]
        result["pages"] = [
            {"key": name, "label": page["label"], "section": page["section"], "mode": page["mode"],
             "count": sum(1 for _ in _entries(name, groups))}
            for name, page in PAGE_CATALOG.items()]
        result["guidance"] = ("count 是可定位对象数，不代表已填或已发布。按 key 读取页面，按 focus 打开对象。"
                              "外部资料写明出处和未核实项。原文证据另核。所有草稿须再由 prepare 校验。")
        return result

    page = PAGE_CATALOG[key]
    entries = list(_entries(key, groups))
    result.update(page={"key": key, **page}, total=len(entries), offset=offset,
                  next_offset=offset+limit if offset+limit < len(entries) else None)
    if group:
        selected_id = identity(target)
        entry = next((item for item in entries if item["type"] == group and item["id"] == selected_id
                      and item.get("kind", "") == kind), None)
        if not entry or group not in page["target_types"] or (group == "edition" and not entry["selected"]):
            raise PermissionError("该对象不属于选定版本的这个页面。请按页面返回的 focus 参数读取。")
    elif key == "edition":
        entry = next(item for item in entries if item["selected"])
    elif "work" in page["target_types"]:
        entry = {"type": "work", **groups["work"][0]}
    else:
        entry = None
    result["targets"] = [{**item, "focus": _focus(key, item, book)}
                         for item in entries[offset:offset+limit]]
    if not entry:
        return result

    request = {k: entry[k] for k in ("type", "id", "kind", "edition_id") if k in entry}
    if entry["type"] == "work":
        detail = {"data": _work_detail(key, page, row, edition), "drafts": row["drafts"],
                  "edit_version": row["edit_version"]}
        if page.get("operation") == "editorial":
            snapshot = object_context("work", book["work_id"])
            detail["editable_fields"] = [f for f in page["fields"] if f in snapshot["editable_fields"]]
            for field in detail["editable_fields"]:
                if field not in detail["data"] and field in snapshot["data"]:
                    detail["data"][field] = snapshot["data"][field]
    else:
        detail = context({"targets": [request], "include_candidates": False}, user)["results"][0]
    result.update(selected=request, current=detail)
    result["page"] = _page_links(result["page"], entry, book, edition, detail, groups)
    if "operation" in page:
        result["draft"] = _draft(page, entry, book, detail, user, locked, target_in_scope,
                                 version_for, lock_fields)
    return result

"""One draft/review/apply service for the UI, Intelligence and external MCP."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid4
from django.db import transaction, IntegrityError
from django.db.models import Q
from django.utils import timezone
from django.core.exceptions import ObjectDoesNotExist
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError
from catalog import models as m
from catalog.services.knowledge_core import require_editor, create_entity, create_assertion, apply_page_patch
from catalog.services.knowledge_sources import digest, require_revision_access
from ingestion.models import AuditEvent

KINDS = {"entity", "alias", "assertion", "wiki_patch"}


def validate_machine_proposals(revision, proposals, actor):
    """Read-only validation for the bounded MCP candidate writer."""
    from catalog.services.social_semantics import evidence_map, _verified_evidence
    from catalog.services.knowledge_core import page_content, validate_page_patch_base
    require_revision_access(revision, actor, editorial=True)
    if not isinstance(proposals, list) or not 1 <= len(proposals) <= 40:
        raise ValidationError("知识草稿每次需要1–40项明确候选。")
    if any(not isinstance(item, dict) for item in proposals):
        raise ValidationError("知识草稿每项须为对象。")
    keys = {str(uuid_value(item.get("id"))) for item in proposals}
    if len(keys) != len(proposals):
        raise ValidationError("候选编号重复。")
    by_id = {str(uuid_value(item["id"])): item for item in proposals}
    for item in proposals:
        if set(item) - {"id", "kind", "payload", "dependencies"} or item.get("kind") not in KINDS:
            raise ValidationError("知识草稿类型或字段未开放。")
        payload = item.get("payload")
        if not isinstance(payload, dict):
            raise ValidationError("知识草稿须包含对象载荷。")
        refs = candidate_references(payload)
        dependencies = item.get("dependencies", [])
        if not isinstance(dependencies, list):
            raise ValidationError("依赖须为候选编号数组。")
        refs |= {str(uuid_value(value)) for value in dependencies}
        if refs - keys or str(uuid_value(item["id"])) in refs:
            raise ValidationError("候选只能引用本批内已声明的候选。")
        if payload.get("operation") or payload.get("identity_decision") not in {None, "pending_human_review"}:
            if item["kind"] != "wiki_patch":
                raise ValidationError("机器只能新增待审身份、异名和陈述，不可合并或修改已有身份。")
        if item["kind"] == "assertion":
            if payload.get("supersedes_id"):
                raise ValidationError("机器陈述候选不能自行替代既有陈述。")
            if payload.get("operation") or not isinstance(payload.get("text"), str) or not payload["text"].strip():
                raise ValidationError("机器只能提出有正文证据的新陈述候选。")
            evidence = payload.get("evidence", [])
            if not evidence:
                raise ValidationError("陈述候选必须有准确原文。")
            mapped = evidence_map(evidence)
            _verified_evidence(mapped, revision, actor)
            if any(row.get("stance") not in {"supports", "opposes", "qualifies", "context"} for row in evidence):
                raise ValidationError("陈述证据角色无效。")
            if payload.get("social_context") is not None:
                from catalog.services.intelligence_social import validate
                resolved = [p["entity_id"] for p in payload.get("participants", []) if isinstance(p.get("entity_id"), str)]
                resolved = list(m.Entity.objects.filter(pk__in=resolved).values_list("pk", flat=True))
                payload["social_context"] = validate(payload["social_context"], revision, actor, mapped, resolved)
        elif item["kind"] == "wiki_patch":
            if payload.get("operation", "add") not in {"add", "replace"} or payload.get("human_edited"):
                raise ValidationError("机器知识页候选不能删除正文或自记人工编辑。")
            block = payload.get("block")
            if not isinstance(block, dict) or block.get("type") != "analysis" or not block.get("text") or not block.get("references"):
                raise ValidationError("知识页候选必须附可见正文与来源。")
            references = block["references"]
            if not isinstance(references, list) or len(references) > 32:
                raise ValidationError("每个候选区块最多32个明确来源。")
            for reference in references:
                if not isinstance(reference, dict) or reference.get("type") not in {"assertion", "anchor"}:
                    raise ValidationError("机器知识页先引用本批陈述或准确原文锚点。")
                key = reference.get("id")
                if isinstance(key, dict):
                    referenced = candidate_references(key)
                    if reference["type"] != "assertion" or len(referenced) != 1 or by_id[next(iter(referenced))]["kind"] != "assertion":
                        raise ValidationError("区块候选引用必须指向本批陈述。")
                elif reference["type"] == "anchor":
                    _verified_evidence({"e0": {"anchor_id": key}}, revision, actor)
                else:
                    statement = m.Assertion.objects.get(pk=uuid_value(key))
                    if statement.sources.exclude(document_revision=revision).exists() or not statement.sources.filter(document_revision=revision).exists():
                        raise ValidationError("既有陈述必须全部属于本次已授权正文修订。")
                    links = list(statement.evidence.values("anchor_id")[:129])
                    if not links:
                        raise ValidationError("既有陈述缺少原文证据。")
                    _verified_evidence(evidence_map(links), revision, actor)
            if payload.get("page_id"):
                page = m.KnowledgePage.objects.get(pk=uuid_value(payload["page_id"]))
                related = page.work_id == revision.asset.edition.work_id or (page.entity_id and m.Assertion.objects.filter(
                    participants__entity_id=page.entity_id, sources__work_id=revision.asset.edition.work_id).exists())
                if not related:
                    raise ValidationError("知识页不属于本次来源的关联范围。")
                blocks, _ = page_content(page)
                validate_page_patch_base(payload, page, blocks, origin="mcp")
            elif str(payload.get("work_id", "")) != str(revision.asset.edition.work_id) and not isinstance(payload.get("entity_id"), dict):
                raise ValidationError("新知识页须属于本次作品或本批身份候选。")
            if not payload.get("block_id") or payload.get("operation", "add") == "replace" and not payload.get("page_id"):
                raise ValidationError("区块须有稳定编号；替换必须指定已有页面。")
    _ordered([SimpleNamespace(pk=str(uuid_value(item["id"])), dependencies=sorted(
        {str(uuid_value(value)) for value in item.get("dependencies", [])} | candidate_references(item["payload"])))
        for item in proposals])
    return proposals


def candidate_references(value):
    if isinstance(value,dict):
        if set(value)=={"change_item"}:
            return {str(uuid_value(value["change_item"]))}
        return set().union(*(candidate_references(v) for v in value.values()))
    if isinstance(value,list):
        return set().union(*(candidate_references(v) for v in value))
    return set()


def proposal_fingerprint(revision_id, kind, payload, proposals, trail=()):
    """Stable across runs, while preserving source, context and opposing evidence."""
    def normalize(value, path=()):
        if isinstance(value, dict):
            if set(value) == {"change_item"}:
                key = str(value["change_item"])
                if key in trail or key not in proposals:
                    raise ValidationError("建议引用缺少依赖项或形成循环。")
                item = proposals[key]
                return {"candidate_fingerprint": proposal_fingerprint(revision_id, item["kind"], item["payload"], proposals, (*trail, key))}
            return {k:normalize(v, (*path, k)) for k,v in value.items() if not (not path and k in {"candidates", "comparisons", "reason", "base_revision"})
                and not (kind == "wiki_patch" and ((not path and k == "block_id") or (path == ("block",) and k == "id")))}
        if isinstance(value, list):
            return [normalize(v, path) for v in value]
        return value
    return digest([str(revision_id), kind, normalize(payload)])


def uuid_value(raw):
    try:
        return UUID(str(raw))
    except (ValueError, TypeError):
        raise ValidationError("缺少合法的请求或对象ID。")


def require_changeset_access(changeset, actor):
    require_editor(actor)
    if changeset.document_revision_id:
        require_revision_access(changeset.document_revision, actor, editorial=True)


@transaction.atomic
def submit_draft(revision, proposals, actor, *, request_id, origin="external", run=None, subject_work=None, subject_entity=None, subject_page=None):
    require_editor(actor)
    if revision:
        require_revision_access(revision, actor, editorial=True)
    elif origin not in {"human", "legacy_candidate"} or not (subject_work or subject_entity or subject_page) or run:
        raise ValidationError("自动分析和外部代理草稿必须指定可核验的正文修订。")
    scope_key = str(revision.pk) if revision else f"work:{subject_work.pk}" if subject_work else f"entity:{subject_entity.pk}" if subject_entity else f"page:{subject_page.pk}"
    request_id = uuid_value(request_id)
    if not isinstance(proposals, list) or len(proposals) > 2000:
        raise ValidationError("每份变更集最多2000项建议。")
    fingerprint = digest([scope_key, proposals, origin])
    previous = m.ChangeSet.objects.filter(request_id=request_id).first()
    if previous:
        if previous.input_hash != fingerprint or previous.created_by_id != actor.pk:
            raise ValidationError("请求ID已用于其他草稿。")
        return previous
    changeset = m.ChangeSet.objects.create(document_revision=revision, created_by=actor,
        request_id=request_id, input_hash=fingerprint, origin=origin, run=run,
        subject_work=subject_work, subject_entity=subject_entity, subject_page=subject_page)
    keys = [str(uuid_value(item.get("id"))) for item in proposals]
    if len(keys) != len(set(keys)) or m.ChangeItem.objects.filter(pk__in=keys).exists():
        raise ValidationError("建议ID重复。")
    proposal_map = dict(zip(keys, proposals))
    seen = set()
    for key, item in zip(keys, proposals):
        kind = item.get("kind")
        dependencies = [str(uuid_value(v)) for v in item.get("dependencies", [])]
        if kind not in KINDS or not isinstance(item.get("payload"), dict) or set(dependencies) - set(keys) or key in dependencies:
            raise ValidationError("建议类型、内容或依赖无效。")
        payload = dict(item["payload"])
        if kind == "wiki_patch" and origin != "human":
            # A generated draft cannot certify its own human review. Only the
            # editor's review operation may mark a modified block as edited.
            payload.pop("human_edited", None)
        references=candidate_references(payload)
        if references-set(keys) or key in references:
            raise ValidationError("建议中的身份引用不属于当前变更集。")
        dependencies=sorted(set(dependencies)|references)
        item_hash = proposal_fingerprint(scope_key, kind, payload, proposal_map)
        if item_hash in seen:
            raise ValidationError("变更集中存在内容和来源完全相同的建议，请保留一项并调整依赖。")
        seen.add(item_hash)
        rejected = m.ChangeItem.objects.filter(fingerprint=item_hash, decision="rejected").order_by("-reviewed_at").first()
        artifact = None
        if item.get("source_artifact_id"):
            artifact = m.CurationArtifact.objects.filter(pk=uuid_value(item["source_artifact_id"]),run=run).first() if run else None
            if not artifact:
                raise ValidationError("建议来源产物不属于此策展任务。")
        m.ChangeItem.objects.create(id=key, changeset=changeset, kind=kind, payload=payload,
            dependencies=dependencies, fingerprint=item_hash, source_artifact=artifact, decision="rejected" if rejected else "pending",
            decision_note=rejected.decision_note if rejected else "", reviewed_by=rejected.reviewed_by if rejected else None,
            reviewed_at=rejected.reviewed_at if rejected else None)
    _ordered(list(changeset.items.all()))
    AuditEvent.objects.create(actor=actor, action="intelligence.draft_submitted", object_type="changeset",
        object_id=str(changeset.pk), after={"count": len(proposals), "origin": origin})
    return changeset


def _ordered(items):
    remaining = {str(item.pk): item for item in items}
    output, done = [], set()
    while remaining:
        ready = [item for item in remaining.values() if not (set(item.dependencies) & set(remaining))]
        if not ready:
            raise ValidationError("变更依赖形成循环。")
        for item in ready:
            output.append(item)
            done.add(str(item.pk))
            del remaining[str(item.pk)]
    return output


def refresh_fingerprints(changeset):
    """Also updates dependent meanings after an editor changes an identity."""
    items = list(changeset.items.select_for_update().all())
    proposals = {str(v.pk):{"kind":v.kind,"payload":v.payload} for v in items}
    scope_key = str(changeset.document_revision_id) if changeset.document_revision_id else f"work:{changeset.subject_work_id}" if changeset.subject_work_id else f"entity:{changeset.subject_entity_id}" if changeset.subject_entity_id else f"page:{changeset.subject_page_id}"
    values = {v.pk:proposal_fingerprint(scope_key,v.kind,v.payload,proposals) for v in items}
    if len(set(values.values())) != len(values):
        raise ValidationError("修改后出现内容和来源完全重复的建议，请保留其中一项。")
    # Temporary, transaction-local keys permit exchanging two valid meanings.
    for item in items:
        m.ChangeItem.objects.filter(pk=item.pk).update(fingerprint=digest(["rehash",str(uuid4()),str(item.pk)]))
    for item in items:
        m.ChangeItem.objects.filter(pk=item.pk).update(fingerprint=values[item.pk])


@transaction.atomic
def review(changeset_id, decisions, actor, *, expected_version):
    require_editor(actor)
    changeset = m.ChangeSet.objects.select_for_update().get(pk=changeset_id)
    require_changeset_access(changeset, actor)
    if changeset.version != expected_version:
        raise ValidationError({"conflict": "审核工作区已变化，请刷新；已保存决定仍保留。"})
    if not isinstance(decisions, list) or not 1 <= len(decisions) <= 2000:
        raise ValidationError("请选择要审核的建议。")
    for decision in decisions:
        item = get_object_or_404(changeset.items.select_for_update(), pk=uuid_value(decision.get("id")))
        if item.application:
            raise ValidationError("已应用的建议请通过正式修订修改。")
        if decision.get("decision") not in {"accepted", "rejected", "deferred", "pending"}:
            raise ValidationError("审核决定无效。")
        if "payload" in decision:
            if not isinstance(decision["payload"], dict):
                raise ValidationError("修改内容必须是结构化对象。")
            if changeset.origin == "academic_compilation":
                # A reviewed paraphrase may change. Its original provenance must remain recoverable.
                for field in ("academic_source", "evidence", "work_id", "block_id", "operation", "human_edited"):
                    if decision["payload"].get(field) != item.payload.get(field):
                        raise ValidationError("学术候选的来源和绑定不可改写，请从新证据另提修订。")
            edited = decision["payload"] != item.payload
            block_edited = decision["payload"].get("block") != item.payload.get("block")
            explicit_dependencies = set(item.dependencies) - candidate_references(item.payload)
            item.payload = decision["payload"]
            references=candidate_references(item.payload)
            if references-set(map(str,changeset.items.values_list("pk",flat=True))) or str(item.pk) in references:
                raise ValidationError("修改后的身份引用不属于当前变更集。")
            item.dependencies=sorted(explicit_dependencies | references)
            if edited and block_edited and item.kind == "wiki_patch":
                item.payload = {**item.payload, "human_edited": True}
        item.decision, item.decision_note = decision["decision"], str(decision.get("note", ""))[:1000]
        item.reviewed_by, item.reviewed_at, item.conflict = actor, timezone.now(), {}
        item.save()
    _ordered(list(changeset.items.all()))
    refresh_fingerprints(changeset)
    changeset.version += 1
    changeset.status = "reviewing"
    changeset.save(update_fields=["version", "status", "updated_at"])
    AuditEvent.objects.create(actor=actor, action="intelligence.reviewed", object_type="changeset",
        object_id=str(changeset.pk), after={"items": [str(d["id"]) for d in decisions], "version": changeset.version})
    return changeset


def _resolved(value, applications):
    if isinstance(value, dict):
        if set(value) == {"change_item"}:
            result = applications.get(str(value["change_item"]))
            if not result or not result.get("id"):
                raise ValidationError("依赖项尚未保存。")
            return result["id"]
        return {k: _resolved(v, applications) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolved(v, applications) for v in value]
    return value


def _groups(items):
    remaining = {str(i.pk): i for i in items}
    while remaining:
        group = {next(iter(remaining))}
        while True:
            expanded = group | {key for key, item in remaining.items() if key in group or set(item.dependencies) & group}
            expanded |= {dep for key in group for dep in remaining[key].dependencies if dep in remaining}
            if expanded == group:
                break
            group = expanded
        yield [remaining.pop(key) for key in sorted(group)]


def _local_page_conflicts(items, all_items, applications, *, origin):
    """Exclude stale/protected blocks before shared identities join transaction groups.

    No candidate is written here. Lock existing destinations and recheck them in
    apply_page_patch; invalid evidence still rolls back its entire transaction group.
    """
    from catalog.services.knowledge_core import page_content, validate_page_patch_base
    targets, ids = {}, {"page_id": set(), "entity_id": set(), "work_id": set()}
    for item in items:
        if item.kind != "wiki_patch":
            continue
        for field in ids:
            value = item.payload.get(field)
            if not value:
                continue
            if isinstance(value, dict) and set(value) == {"change_item"}:
                key = str(value["change_item"])
                dependency = all_items.get(key)
                value = applications.get(key, {}).get("id") or (
                    dependency.payload.get("existing_id") if dependency and dependency.kind == "entity" else None)
            try:
                value = UUID(str(value))
            except (ValueError, TypeError):
                break  # New/invalid identities are handled by the application transaction.
            targets[str(item.pk)] = (field, value)
            ids[field].add(value)
            break
    pages = m.KnowledgePage.objects.select_for_update().filter(
        Q(pk__in=ids["page_id"]) | Q(entity_id__in=ids["entity_id"]) | Q(work_id__in=ids["work_id"]))
    lookup, contents = {}, {}
    for page in pages:
        for field, value in (("page_id", page.pk), ("entity_id", page.entity_id), ("work_id", page.work_id)):
            if value:
                lookup[(field, value)] = page
    blocked = {}
    for item in items:
        page = lookup.get(targets.get(str(item.pk)))
        if page is None:
            continue
        if page.pk not in contents:
            contents[page.pk] = page_content(page)[0]
        try:
            validate_page_patch_base(item.payload, page, contents[page.pk], origin=origin)
        except ValidationError as exc:
            if isinstance(exc.detail, dict) and "conflict" in exc.detail:
                blocked[str(item.pk)] = {"reason": str(exc.detail["conflict"]), "page_id": str(page.pk),
                    **({"block_id": str(exc.detail["block_id"])} if "block_id" in exc.detail else {})}
    return blocked


@transaction.atomic
def apply(changeset_id, selected_ids, actor, *, request_id, expected_version):
    require_editor(actor)
    changeset = m.ChangeSet.objects.select_for_update().get(pk=changeset_id)
    require_changeset_access(changeset, actor)
    selected = sorted(set(str(uuid_value(v)) for v in selected_ids))
    request_id = uuid_value(request_id)
    fingerprint = digest([str(changeset.pk), selected, expected_version])
    receipt = m.ChangeReceipt.objects.filter(request_id=request_id).first()
    if receipt:
        if receipt.input_hash != fingerprint or receipt.actor_id != actor.pk:
            raise ValidationError("请求ID已用于其他保存操作。")
        return receipt.result
    if changeset.version != expected_version:
        raise ValidationError({"conflict": "工作区版本已变化，请重新读取审核决定。"})
    all_items = {str(i.pk): i for i in changeset.items.select_for_update().all()}
    if not selected or set(selected) - all_items.keys():
        raise ValidationError("请选择当前变更集中的建议。")
    if changeset.origin == "academic_compilation" and any(not all_items[k].application for k in selected):
        from .academic_review import validate_pending
        validate_pending(changeset, list(all_items.values()), actor)
    applications = {key: item.application for key, item in all_items.items() if item.application}
    eligible, blocked = [], {}
    for key in selected:
        item = all_items[key]
        if item.application:
            continue
        missing = [dep for dep in item.dependencies if not all_items[dep].application and (
            dep not in selected or all_items[dep].decision != "accepted")]
        if item.decision != "accepted" or missing:
            blocked[key] = {"reason": "尚未确认" if item.decision != "accepted" else "依赖尚未确认或未选择", "dependencies": missing}
        else:
            eligible.append(item)
    blocked.update(_local_page_conflicts(eligible, all_items, applications, origin=changeset.origin))
    # A blocked ancestor prevents its descendants, not its already reviewed
    # prerequisites or sibling blocks sharing those prerequisites.
    while True:
        descendants = {str(item.pk): {"reason": "依赖项存在冲突或尚未保存", "dependencies": sorted(set(item.dependencies) & blocked.keys())}
            for item in eligible if str(item.pk) not in blocked and set(item.dependencies) & blocked.keys()}
        if not descendants:
            break
        blocked.update(descendants)
    for key, conflict in blocked.items():
        m.ChangeItem.objects.filter(pk=key).update(conflict=conflict)
    eligible = [item for item in eligible if str(item.pk) not in blocked]
    for group in _groups(eligible):
        local = dict(applications)
        try:
            with transaction.atomic():
                for item in _ordered(group):
                    payload = _resolved(deepcopy(item.payload), local)
                    if item.kind == "entity":
                        if payload.get("operation") == "profile_patch":
                            if changeset.origin != "human":
                                raise ValidationError("类型资料修改须由管理员在知识工作区提出。")
                            from .knowledge_profiles import stage_profile
                            result = stage_profile(payload, actor, request_key=f"change:{item.pk}")
                        else:
                            obj = create_entity(payload, actor, source_work=changeset.document_revision.asset.edition.work if changeset.document_revision_id else changeset.subject_work)
                            result = {"type": "entity", "id": str(obj.pk), "status": obj.status}
                    elif item.kind == "assertion":
                        if payload.get("operation") == "withdraw":
                            if changeset.origin != "human":
                                raise ValidationError("自动建议不能撤回人工陈述。")
                            from catalog.services.academic_relations import stage_withdrawal
                            result = stage_withdrawal(payload, actor)
                        else:
                            obj = create_assertion(payload, changeset.document_revision, actor,
                                allow_citation=changeset.origin == "human", subject_work=changeset.subject_work)
                            if changeset.origin == "academic_compilation":
                                obj.origin = {**obj.origin, "academic_source": payload["academic_source"],
                                              "source_change_item": str(item.pk)}
                                obj.save(update_fields=["origin"])
                            result = {"type": "assertion", "id": str(obj.pk), "status": obj.status}
                    elif item.kind == "alias":
                        from .knowledge_aliases import stage_alias
                        result = stage_alias(payload, actor, request_key=f"change:{item.pk}", changeset=changeset)
                    else:
                        obj = apply_page_patch(payload, actor, request_key=f"change:{item.pk}", origin=changeset.origin)
                        result = {"type": "editorial_revision", "id": str(obj.pk), "page_id": str(obj.target_id), "status": "draft"}
                    item.application, item.conflict = result, {}
                    item.save(update_fields=["application", "conflict", "updated_at"])
                    local[str(item.pk)] = result
            applications = local
        except (ValidationError, IntegrityError, KeyError, ValueError, ObjectDoesNotExist) as exc:
            reason = str(exc.detail) if isinstance(exc, ValidationError) else "该事务组无法保存，请核对身份、来源和依赖。"
            for item in group:
                blocked[str(item.pk)] = {"reason": reason}
                m.ChangeItem.objects.filter(pk=item.pk).update(conflict={"reason": reason})
    changeset.version += 1
    changeset.status = "applied" if all(i.application or i.decision == "rejected" for i in changeset.items.all()) else "partial"
    changeset.save(update_fields=["version", "status", "updated_at"])
    result = {"changeset_id": str(changeset.pk), "version": changeset.version,
        "saved": {key: applications[key] for key in selected if key in applications}, "blocked": blocked,
        "publication": "drafts_only"}
    m.ChangeReceipt.objects.create(changeset=changeset, request_id=request_id, input_hash=fingerprint, result=result, actor=actor)
    AuditEvent.objects.create(actor=actor, action="intelligence.applied", object_type="changeset",
        object_id=str(changeset.pk), after={"saved": list(result["saved"]), "blocked": list(blocked)})
    return result

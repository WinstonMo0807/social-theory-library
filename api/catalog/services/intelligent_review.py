"""STL Intelligent orchestration. Outputs are evidence and draft suggestions only."""
import hashlib
import json
import re
from collections import defaultdict

from rest_framework.exceptions import APIException

from catalog import intelligent as ai
from catalog.contracts.identifiers import isbn13_from_10
from catalog.models import Edition
from distribution import intelligent_budget as budget
from distribution.edge_budget import BudgetUnavailable
from .field_locks import state
from .intelligent_harness import parse_plan, route
from .workspace_edits import workspace_edit_version
from . import intelligent_sources as source

MODEL_FIELDS = ai.REMOTE | {"original_title", "subtitle", "authors", "translators", "version_label", "volume"}
ANGLES = {"context": "这些材料分别讨论了怎样的历史条件和研究对象？",
          "method": "各篇采用了哪些材料和方法，结论的适用范围有什么差别？",
          "definition": "同一术语在不同文本中分别指什么，哪些用法需要区分？",
          "dispute": "哪些段落提出了不同解释，又有哪些只是转述？"}


class Changed(APIException):
    status_code = 409
    default_detail = "书目、文件或人工决定已变化，请刷新后再核对。"


def parse_model(task, text, rows):
    """A model can point to evidence. It cannot invent a source, quote, fact or relationship."""
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate")
        return dict(pairs)

    if not isinstance(text, str) or len(text) > 4096:
        raise ValueError("invalid result")
    obj = json.loads(text, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise ValueError("invalid result")

    from .intelligent_guide import LABELS, parse_choice
    if task in LABELS:
        if task=="prose" and rows and rows[0].get("dialog") and "side" in rows[0]:
            from .intelligent_dialog import recover_anchor
            obj=recover_anchor(obj,rows)
        return parse_choice(task, obj, rows)
    if task == "plan":
        return parse_plan(obj, rows[0]["value"])

    def valid(n):
        return type(n) is int and (2 if task == "curation" else 1) <= n <= len(rows)

    result = {}
    if task == "catalog":
        for name, item in obj.items():
            if name not in MODEL_FIELDS or not isinstance(item, list) or len(item) != 2:
                continue
            n, value = item
            if (valid(n) and source.public_line(value) and value == value.strip()
                    and value in rows[n-1]["value"]):
                value = ai.checked_match(name, n-1, value, rows)
                if source.public_line(value):
                    result[name] = (n-1, value)
    else:
        if isinstance(obj.get("pairs"), list):
            result["pairs"] = [(a-1, b-1) for pair in obj["pairs"] if isinstance(pair, list)
                                and len(pair) == 2 for a, b in [pair] if valid(a) and valid(b) and a != b][:2]
        if task == "quality" and "pairs" in result:
            result["pairs"] = [(a, b) for a, b in result["pairs"] if rows[a]["value"] != rows[b]["value"]
                               and rows[a]["value"].partition(" · ")[0] == rows[b]["value"].partition(" · ")[0]]
        if task == "curation":
            if isinstance(obj.get("order"), list):
                order = obj["order"]
                result["order"] = list(dict.fromkeys(n-1 for n in order if valid(n)))[:4] if all(
                    valid(n) for n in order) else []
            if "pairs" in result:
                result["pairs"] = [(a, b) for a, b in result["pairs"]
                                   if {a, b}.issubset(result.get("order", []))][:1]
            concept = obj.get("concept")
            if isinstance(concept, list) and len(concept) == 2 and valid(concept[0]):
                n, phrase = concept
                if (isinstance(phrase, str) and 2 <= len(phrase) <= 18 and n-1 in result.get("order", [])
                        and phrase in rows[n-1]["value"] and source.public_line(phrase)):
                    result["concept"] = phrase
            if isinstance(obj.get("angle"), str) and obj["angle"] in ANGLES:
                result["angle"] = obj["angle"]
    return result


def plan(data):
    command = data.get("command", "")
    if data["kind"] in {"catalog", "manual"} and re.search("质检|发布|上架|漏项", command):
        return "quality"
    if (data["kind"] not in {"catalog", "manual"} or
            re.search("策划|策展|导读|观点|争议|对读|传承|学派|流派|查找原文|相关作品", command)):
        return "curation"
    return "catalog"


def keywords(command, values):
    text = re.sub(r"^.*?(?:围绕|关于|以《|研究|查找|策划一组|比较|梳理|对读)", "", command)
    text = re.split(r"》|建立|编写|策划|生成|撰写|做一个|的[相学理主作]|特别|[。！？]", text)[0].strip()
    if (text in {"", "相关作品", "原文", "争议", "观点", "关联材料", "导读", "材料"} or text == command and re.search("核对|帮我|导读|策展|检查|补充|选材|找原文", text)):
        current = values.get("title") or values.get("topics") or ""
        return [current] if 2 <= len(current) <= 80 else []
    return list(dict.fromkeys(t.strip("《》 ") for t in re.split(r"[，、,；]|以及|与|和", text)
                              if 2 <= len(t.strip("《》 ")) <= 80))[:4]


def snapshot(edition_id, version):
    edition = Edition.objects.select_related("work").get(pk=edition_id)
    if workspace_edit_version(edition) != version:
        raise Changed()
    asset = source.asset_for(edition)
    from .intelligent_capture import bind_file
    bind_file(asset)
    return edition, asset, hashlib.sha256(ai.pack([version, file_identity(asset)])).hexdigest()


def file_identity(asset):
    identity = [str(asset.pk), asset.sha256, asset.text_revision, asset.access_status] if asset else []
    if asset and asset.current_source:
        identity.extend([str(asset.current_source.pk), asset.current_source.text_checksum])
    return identity


def check_source(data, fingerprint):
    if data.get("edition") and snapshot(data["edition"], data["version"])[2] != fingerprint:
        raise Changed()


def model(task, rows, actor, fingerprint, notes, batch):
    short = []
    for row in rows:
        if len(short) == 16:
            break
        if source.public_line(row["value"]) and len(ai.pack([r["value"] for r in short + [row]])) < 2220:
            short.append(row)
    if len(short) < (1 if task in {"catalog","plan"} else 2):
        notes.append("缺少适合发送的书目短行，跳过模型。")
        return {}, []
    if not ai.configured():
        notes.append("Workers AI 未配置，已保留本地结果。")
        return {}, []
    try:
        from .intelligent_guide import LANE
        lane = task if task in ("catalog", "curation", "quality") else LANE.get(task, "curation")
        if not batch and task=="prose" and all(r.get("dialog") is True for r in short):
            lane = "dialog"
        result, note = ai.analyze(short, str(actor.pk), fingerprint, task, "batch" if batch else lane)
        if note not in notes:
            notes.append(note)
        return result, short
    except BudgetUnavailable as exc:
        if batch:
            raise
        notes.append(str(exc))
    except ValueError:
        notes.append("模型的回答没通过核对。请补充依据，或换一组材料。")
    except Exception:
        notes.append("模型暂不可用。已保留查到的来源。")
    return {}, []


def curate(data, decision, actor, notes):
    terms = decision.terms
    if not terms:
        notes.append("请填写名称，或在指令中写明主题。")
        return [], ""
    dedicated = data["kind"] in {"topic", "theory", "scholar"}
    links = source.curation_sources(terms, decision.online and not dedicated, notes)
    if decision.online and dedicated:
        from .intelligent_references import lookup, clean_query
        category = "person" if data["kind"] == "scholar" else "subject"
        if clean_query(category, terms[0]):
            found = lookup(category, terms[0], actor)
            links.extend(found["links"])
            notes.extend(found["notes"])
            if found["links"]:
                notes.append("外部记录只供查证，请打开来源核对。")
        else:
            notes.append("请另填可公开的姓名或学术词。")
    if data["command"] and not any(r["kind"] == "馆内相关作品" for r in links):
        from .intelligent_materials import indexed_passages
        for q in indexed_passages(terms, actor, notes):
            links.append({"kind": "馆内相关作品", "label": q["title"], "text": "正文命中",
                          "edition_id": str(q["edition_id"]),
                          "url": f"/admin/library/works/{q['work']}?edition={q['edition_id']}"})
            links.append({"kind": "关键词所在原页", "label": q["title"],
                          "text": f"PDF 第 {q['page']} 页 · {q['text']}", "url": q["url"]})
    if "relations" in decision.tools or "passages" in decision.tools:
        from .intelligent_materials import materials
        reference = data.get("object")
        refs = [reference] if reference else []
        if not refs and data.get("edition"):
            refs = [{"kind":"work", "id":Edition.objects.only("work_id").get(pk=data["edition"]).work_id}]
        if refs:
            evidence = materials({"refs":refs, "command":"、".join(terms), "cloud":False}, actor, lookup=False)
            for pair in evidence["relations"]:
                links.insert(0, {"kind":"已发布关系", "label":pair["left"]["label"]+" · "+pair["right"]["label"],
                                 "text":pair["relation"], "url":pair["right"]["url"]})
            for item in evidence["quotes"]:
                if not any(r.get("url") == item["url"] for r in links):
                    links.append({"kind":"关键词所在原页", "label":item["title"], "url":item["url"],
                                  "text":f"PDF 第 {item['page']} 页 · {item['text']}"})
    weights = {"identity": "同名人物","relations":"已发布关系","works":"馆内相关作品","passages":"关键词所在原页"}
    priority = [weights[t] for t in decision.tools if t in weights]
    links.sort(key=lambda r: priority.index(r["kind"]) if r["kind"] in priority else len(priority))
    focus = "、".join(terms)
    chosen = [link for link in links if link["kind"] == "馆内相关作品"]
    angle = "dispute" if re.search("争议|反驳|批评", data["command"]) else "context"
    concept = ""
    angle = decision.angle or angle
    if decision.cloud and source.public_line(focus) and links:
        # A work may occur once as a title and again for every matching page.
        # Offer it once, ahead of other material, without sending the page text.
        titles = {}
        public = source.published_titles(editions=[r["edition_id"] for r in chosen if r.get("edition_id")])
        for n, r in enumerate(links):
            if r["kind"] == "馆内相关作品" and (r.get("edition_id"), r["label"]) in public:
                titles.setdefault(r["label"], n)
        if len(titles) < len(chosen):
            notes.append("只向模型提供已发布的题名，同名作品只列一次。")
        rows = [{"value": focus}] + [{"value": label, "link": n} for label, n in titles.items()]
        selection, rows = model("curation", rows, actor, focus, notes, False)
        if "order" in selection:
            chosen = [links[rows[n]["link"]] for n in selection["order"]]
            if not chosen:
                notes.append("模型未选出可核对的材料，保留检索结果供手动选择。")
        for a, b in selection.get("pairs", []):
            notes.append(f"建议对读「{rows[a]['value']}」与「{rows[b]['value']}」，关系待核。")
        angle = decision.angle or selection.get("angle", angle)
        concept = selection.get("concept", "")
    if not chosen:
        return links, ""
    # A question relates selected materials without converting a co-occurrence into a fact.
    for n, link in enumerate(chosen[:4], 1):
        link["rank"] = n
    reading = "、".join("「" + link["label"] + "」" for link in chosen[:4])
    lens = f"留意“{concept}”在文中的具体用法。" if concept else ""
    return links, f"围绕“{focus}”，从{reading}读起。{lens}{ANGLES[angle]} 先标出作者自己的论述，再与引述、限定和反例逐段对照。"


def review(data, actor, *, batch=False):
    edition = asset = None
    fingerprint = ""
    values, allowed = {}, set()
    if data.get("edition"):
        edition, asset, fingerprint = snapshot(data["edition"], data["version"])
        protected = set(edition.field_decisions.filter(status__in=["confirmed", "conflict", "not_applicable"])
                        .values_list("field_name", flat=True))
        for row in state(edition, actor):
            key = row["name"]
            if key in source.SCALARS | source.GROUPS:
                values[key] = source.clean(key, row["display_value"])
                if (row["can_edit"] and not row["locks"] and key not in protected
                        and row["value"] in ("", None) and key in source.SCALARS):
                    allowed.add(key)
        if not asset and edition.assets.filter(kind="normalized").exists():
            data = {**data, "cloud": False, "online": False}
    values.update({key: source.clean(key, v) for key, v in data.get("values", {}).items()})
    allowed -= set(data.get("edited", []))
    if edition and edition.publisher_authority_id:
        allowed.discard("publisher")
    notes, links, entries, draft = [], [], [], ""
    manual, groups = None, []
    blockers, warnings = [], []
    decision = route(data, values, actor, notes, default_task=plan, default_terms=keywords, select=model)
    task = decision.aim
    from .intelligent_capture import bind_file
    bind_file(asset)
    if task == "curation":
        links, draft = curate(data, decision, actor, notes)
    else:
        pool = defaultdict(dict)
        errors = {key: source.problem(key, v) for key, v in values.items() if source.problem(key, v)}

        def add(key, value, origin, quote, *, page=None, strong=False, url=""):
            if key not in source.SCALARS | source.GROUPS or not isinstance(value, (str, int, list)):
                return
            value = source.clean(key, value)
            if not value or len(value) > 300 or source.problem(key, value):
                return
            item = pool[key].setdefault(value, {"value": value, "sources": [], "strong": False})
            item["strong"] |= strong
            evidence = {"label": origin, "quote": str(quote)[:165], "page": page,
                        "url": f"/reader/{asset.pk}?page={page}" if asset and page else url}
            if evidence not in item["sources"] and len(item["sources"]) < 4:
                item["sources"].append(evidence)

        lines = source.selector(asset)
        if asset:
            source.local_candidates(asset, lines, add, notes)
        if edition and not lines:
            notes.append("暂无可核对的本版页文，仍可手工编目。")
        effective = dict(values)
        for key, variants in pool.items():
            if not effective.get(key) and len(variants) == 1:
                effective[key] = next(iter(variants))
        identifiers = ("isbn10", "isbn13", "doi")
        if (effective.get("isbn10") and effective.get("isbn13") and "isbn10" not in errors
                and isbn13_from_10(effective["isbn10"]) != effective["isbn13"]):
            errors["isbn13"] = "与 ISBN-10 指向不同版本"
        if effective.get("publication_date") and effective.get("publication_year") and (
                effective["publication_date"][:4] != effective["publication_year"]):
            errors["publication_year"] = "出版日期与年份不一致"
        links = source.catalog_links(effective, edition.pk if edition else None, notes)
        # Never promote a guessed title or a field derived from non-public pages to an
        # external query. Valid ISBN and DOI lookups do not require sending page text.
        export_pages = bool(not batch and (decision.cloud or decision.online) and source.public_file(asset))
        registry_values = defaultdict(set)
        if decision.online:
            # Always prefer a single stable identifier over sending any title.
            query = next(({k: effective[k]} for k in ("doi", "isbn13", "isbn10")
                          if effective.get(k) and source.public_line(effective[k])), {})
            title = values.get("title", "") if not batch else ""
            if not query and source.public_line(title):
                query = {"title": title}
            disputed = any(len(pool.get(k, {})) > 1 or
                            (values.get(k) and pool.get(k) and values[k] not in pool[k]) for k in identifiers)
            if set(errors).intersection(identifiers) or not query or disputed:
                notes.append("缺少可公开查询的有效题名或标识，已跳过联网。")
            else:
                try:
                    records, messages, groups = source.registry(query, str(actor.pk))
                    notes.extend(messages)
                    for key, value, provider, clue, url in records:
                        if "title" not in query or key in {"title", "authors", "language"}:
                            add(key, value, provider, clue, url=url)
                            if key in source.SCALARS and source.public_line(value):
                                registry_values[key].add(value)
                except Exception:
                    notes.append("免费书目来源暂不可用，保留馆内核对结果。")
        if decision.cloud and asset and not export_pages:
            notes.append("文件正文仅在馆内核对，未发送到云端。")
        if decision.cloud and batch:
            # Compare only two public providers' values for the same identifier.
            # Never mix local extraction, a draft value, or two books in one batch call.
            conflicts=[{"value":k+" · "+v} for k in sorted(registry_values)
                       if len(registry_values[k])>1 for v in sorted(registry_values[k])[:2]]
            if conflicts:
                check, used = model("quality", conflicts, actor, fingerprint, notes, True)
                for left,right in check.get("pairs",[]):
                    notes.append(f"公开记录有差异，请核对“{used[left]['value']}”和“{used[right]['value']}”。")
        if decision.cloud and not batch and (not asset or export_pages):
            if task == "quality":
                rows = [{"value": k + " · " + v} for k in sorted(pool)
                        for v in dict.fromkeys([values.get(k, ""), *pool[k]]) if v]
                result, rows = model(task, rows, actor, fingerprint, notes, batch)
                for a, b in result.get("pairs", []):
                    notes.append(f"模型提示复核「{rows[a]['value']}」与「{rows[b]['value']}」。")
            elif any(not values.get(k) and not pool.get(k) for k in MODEL_FIELDS) or data["command"]:
                rows = source.catalog_model_rows(lines,values.get("title",""))
                result, rows = model(task, rows, actor, fingerprint, notes, batch)
                for key, (n, val) in result.items():
                    add(key, val, "模型定位 · PDF", rows[n]["value"], page=rows[n]["page"])
        if any(link["kind"] == "可能重复" for link in links):
            notes.append("馆内存在相近记录，请核对是否同一版次。")
        if task == "quality" and edition:
            from ingestion.services.publication import publication_preflight
            preflight = publication_preflight(edition)
            blockers, warnings = preflight["blockers"], preflight["warnings"]
        # ISBN-10/13 must describe the same printing, including registry candidates.
        numbers = {}
        for k in identifiers[:2]:
            numbers[k] = set(pool.get(k, {}))
            if values.get(k) and k not in errors:
                numbers[k].add(values[k])
        if numbers["isbn10"] and numbers["isbn13"] and (
                {isbn13_from_10(n) for n in numbers["isbn10"]} != numbers["isbn13"]):
            errors.update(isbn13="两种书号指向不同版本", isbn10="两种书号指向不同版本")
        for key in sorted(set(pool) | set(errors) | {"title", "authors", "publisher", "publication_year"}):
            current = values.get(key, "")
            variants = pool.get(key, {})
            mismatch = bool(current and any(current.casefold() != v.casefold() for v in variants))
            conflict = bool(errors.get(key) or mismatch or len(variants) > 1)
            if current and not conflict and not variants:
                continue
            category = "review" if conflict else "checked" if current else "missing"
            writable = (key in allowed and key != "language" and not current and not conflict and bool(variants)
                        and (key not in identifiers or not set(errors).intersection(identifiers)))
            entries.append({"field": key, "current": current, "options": list(variants.values())[:5],
                            "category": category, "reason": errors.get(key, ""), "writable": writable,
                            "auto": writable and key in identifiers and not set(errors).intersection(identifiers)
                                    and not any(len(pool.get(i, {})) > 1 for i in identifiers)
                                    and not any(r["kind"] == "可能重复" for r in links)
                                    and not any(values.get(k) and pool.get(k) and values[k] not in pool[k]
                                                for k in ("title", "publisher", "publication_year"))
                                    and next(iter(variants.values()))["strong"]})
        if data["kind"] == "manual" and len(groups) == 1 and not errors:
            from catalog.manual_catalog_candidates import signed_prefill
            group = groups[0]
            # Only an exact identifier can support a combined version-specific fill.
            if (group["version_status"] == "identifier_matched" and "title" not in query
                    and len({ev.get("source_record_id") for ev in group["evidence"] if ev.get("source_record_id")}) == 1
                    and not any(e["category"] == "review" and e["field"] in {"title", "authors", "publisher",
                                "publication_year", "version_label", *identifiers} for e in entries)):
                selected = {e["field"] for e in entries if e["category"] == "missing" and len(e["options"]) == 1
                            and e["field"] not in data.get("edited", [])
                            and source.clean(e["field"], group["fields"].get(e["field"])) == e["options"][0]["value"]}
                manual = signed_prefill(group, actor.pk, selected)
        if task == "quality":
            notes.append("发布要求依据已保存的版本。未保存的输入仅参与本次核对。")
    if decision.focus:
        entries.sort(key=lambda r: r["field"] != decision.focus)
    check_source(data, fingerprint)
    return {"task": task, "steps": decision.summary, "fingerprint": fingerprint, "entries": entries, "links": links, "draft": draft,
            "manual": manual,
            "notes": list(dict.fromkeys(notes + warnings)), "blockers": blockers,
            "quota": budget.status(str(actor.pk)), "configured": ai.configured()}

"""Second reading of uncovered evidence and ambiguous speaker assignments."""
import re
from collections import defaultdict
from dataclasses import replace

from rest_framework.exceptions import ValidationError

from catalog.services.intelligence_provider import fits_input
from catalog.services.intelligence_claim_coverage import _overlap
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIInvalidOutput

PROTOCOL = "evidence_recheck_v1"
KEYED_PROTOCOL = "evidence_recheck_keyed_v2"
KEYED_PROMPT = (
    "请逐项对照 sources。targets 是要核实的不同问题，prior 是可能有误的旧稿。逐项用各自编号回答。"
    "focus 是本项所引句号。若已有候选完整表达主张、条件和说话者才选 keep:候选号。"
    "确需改正选 fix:候选号，独立遗漏选 add，写全命题，标出归属、条件和原句。"
    "作者自己用 author，转述用 reports，自己解读他人用 interprets。outer 是原说者，inner 仅用于二层转引。"
    "找不到依据用 absent，无法确定用 unclear。不要用邻近人名推定归属。"
)
# These cues select passages to reread. They cannot establish a claim or its speaker.
VOICE = re.compile(r"认为|指出|提出|概括|所说|所讲|转述|援引|研究发现|according to|argue[ds]?|cited (?:in|by)", re.I)
CONTRAST = re.compile(r"相反|然而|反过来|相比|相比较|例外|分别|[两三四五]种|[两三四五]项|一方面|另一方面|此前|此后|前后|颠倒|有别于|相对于|whereas|in contrast|contrasts? with|unlike|except|respectively|opposite|revers(?:al|ing|e[ds]?)|contrary|compared (?:to|with)|rather than|different from", re.I)
PROMPT = (
    "逐项核对 targets。sources 是唯一依据，prior 和旧抽取都是待检假设。"
    "如果原文是引用、作者对他人研究的概括或作者补充的例外，请分别辨明原说者与转述者。"
    "保留比较双方、方向、时间、否定和成组列举。不能从邻近人名推定说话者。"
    "keep 表示 prior 中指定条目已完整表达该项且归属与条件正确；fix 修订该条；"
    "add 表示有独立且缺失的主张；absent 表示原句确实没有该主张；unclear 表示无法判断。"
    "同一条目标只答一次。fix 或 add 用完整中文命题，选择支持它的句号，"
    "author 是本文作者，reports 是转述，interprets 是本文作者概括他人。"
    "outer 是首先被引的人，inner 仅用于确有两层转引时。已有人名用给定编号。"
    "未能说明归属时答 unclear。不得用 keep 掩盖较弱、缺项或归属错误的候选。"
)


def _speaker_risk(source, names, candidate):
    from .intelligence_claim_voice import mentions
    return bool(VOICE.search(source) and any(mentions(n, source) for n in names)
                and not candidate["unresolved_names"])


def review_targets(artifact, segments, focus, drafts, people):
    """Identify uncovered source spans, prior hypotheses and explicit voice conflicts."""
    prior = {}
    for i, (_, payload, _) in enumerate(drafts):
        ids = [s for s in focus if any(_overlap(seg, segments[s]) for e in payload["evidence"]
                                      if e["stance"] == "supports" for seg in e["segments"])]
        prior[f"p{i}"] = {"text": payload["text"], "focus": ids, "speakers": payload["unresolved_names"],
                          "conditions": payload.get("conditions", {})}
    targets = []
    upstream = []
    statements_by_prior = defaultdict(set)
    for i, raw in enumerate(artifact.output.get("assertions", [])):
        ids = [s for s in focus if any(_overlap(e, segments[s]) for e in raw.get("evidence", []))]
        if not ids:
            continue
        neighbors = [key for key, p in prior.items() if set(ids).intersection(p["focus"])]
        name = raw.get("claimant", "")
        expected = name if name in people.values() else ""
        upstream.append({"upstream": i, "hint": raw["text"], "focus": ids, "prior": neighbors, "check_name": expected})
        for key in neighbors:
            statements_by_prior[key].add(raw["text"])
    for item in upstream:
        neighbors, expected = item["prior"], item["check_name"]
        shared = any(len(statements_by_prior[k]) > 1 for k in neighbors)
        if (not neighbors or expected and not any(expected in prior[k]["speakers"] for k in neighbors)
                or shared and not any(item["hint"] == prior[k]["text"] for k in neighbors)):
            targets.append(item)
    for sid in focus:
        source = segments[sid]["exact"]
        neighbors = [k for k,p in prior.items() if sid in p["focus"]]
        risky = [k for k in neighbors if _speaker_risk(source, people.values(), drafts[int(k[1:])][1])]
        if risky or CONTRAST.search(source) or (not neighbors and VOICE.search(source)):
            targets.append({"focus": [sid], "prior": neighbors, "check_speaker": bool(risky),
                            "check_comparison": bool(CONTRAST.search(source))})
    return prior, targets


def _schema(targets, focus, refs, people, prior):
    from .intelligence_claim_voice import _schema as voice_schema
    schema = voice_schema({}, focus, refs, people)
    items = schema["properties"]["claims"]
    items.update(maxItems=len(targets))
    row = items["items"]
    row["properties"].update(
        id={"type":"string", "enum":list(targets)},
        action={"type":"string", "enum":["keep","fix","add","absent","unclear"]},
        existing={"type":"string","enum":["NONE",*prior]})
    row["required"] = list(row["properties"])
    return schema


def keyed_schema(targets, refs, people):
    from .intelligence_claim_voice import _schema as voice_schema

    def obj(properties):
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    def choices(values):
        return {"type": "string", "enum": list(values)}

    fields = {}
    for key, target in targets.items():
        prior = target["prior"]
        short = obj({"action": choices(["unclear", "absent", *("keep:" + p for p in prior)]),
                     "focus": choices(target["focus"])})
        details = voice_schema({}, target["focus"], refs, people)["properties"]["claims"]["items"]["properties"].copy()
        del details["id"]
        correction = obj({"action": choices(["add", *("fix:" + p for p in prior)]), **details})
        fields[key] = {"anyOf": [short, correction]}
    return obj(fields)


def _keyed_decisions(output, targets):
    if set(output) != set(targets):
        raise AIInvalidOutput("复查编号与本次请求不一致。")
    decisions = []
    for key in targets:
        row = output[key]
        action, _, existing = row["action"].partition(":")
        decisions.append({**row, "id":key, "action":action, "existing":existing or "NONE"})
    return decisions


def recheck(run, artifact, config, lease, data, segments, focus, people, drafts):
    from .intelligence import FULL_CLAIM_REVIEW, _model_artifact
    from .intelligence_claim_check import _candidate, unsupported_quantity
    from .intelligence_claim_voice import _decision
    from .intelligence_social import validate
    from .social_semantics import evidence_map

    prior, targets = review_targets(artifact, segments, focus, drafts, people)
    from . import intelligence_claim_role as role

    reading = getattr(run, "scope", {}).get("claim_reading")
    repair_roles = reading in {role.PROTOCOL, FULL_CLAIM_REVIEW}
    keyed = reading == KEYED_PROTOCOL or repair_roles
    protocol, prompt = (KEYED_PROTOCOL, KEYED_PROMPT) if keyed else (PROTOCOL, PROMPT)
    receipts, additions, fixes = [], [], {}
    conflicting_fixes = set()
    for offset in range(0, len(targets), 3):
        batch = {f"t{i}":t for i,t in enumerate(targets[offset:offset+3],offset)}
        choices = {k:prior[k] for t in batch.values() for k in t["prior"]}
        packet = {"protocol":protocol, "revision":data["revision"], "source":str(artifact.pk),
                  "source_hash":artifact.output_hash, "sources":data["sources"], "focus":focus,
                  "people":people, "targets":batch, "prior":choices}
        schema = keyed_schema(batch,segments,people) if keyed else _schema(batch,focus,segments,people,choices)
        bounded = replace(config,max_output_tokens=min(config.max_output_tokens,1200))
        decisions = []
        receipt_id = None
        failure = ""
        if fits_input(bounded,prompt,packet,schema):
            try:
                receipt = _model_artifact(run,5,"claim-recheck:"+digest(packet),packet,prompt,schema,bounded,lease)
                receipt_id = str(receipt.pk)
                decisions = _keyed_decisions(receipt.output, batch) if keyed else receipt.output["claims"]
            except AIInvalidOutput as exc:
                failure = str(exc)
        else:
            failure = "复查材料超过本地模型输入预算。"
        for key,target in batch.items():
            log = {"target":target, "source_artifact_id":str(artifact.pk), "source_output_hash":artifact.output_hash,
                   "review_artifact_id":receipt_id, "target_id":key, "status":"unresolved"}
            receipts.append(log)
            matches = [(i,d) for i,d in enumerate(decisions) if d["id"]==key]
            if len(matches)!=1:
                log["reason"]=failure or "复查未逐项返回唯一判断。"
                continue
            idx,d = matches[0]
            action,old = d["action"],d["existing"]
            if (d["focus"] not in target["focus"] or
                    action in ("keep","fix") and old not in target["prior"] or
                    action in ("add","absent","unclear") and old!="NONE"):
                log["reason"]="复查未对应原先的论点或原页。"
                continue
            if action in ("absent","unclear"):
                log["reason"]=d.get("text") or "原文仍需核对。"
                continue
            if action=="keep":
                if (d["focus"] not in prior[old]["focus"] or
                        target.get("check_speaker") and not prior[old]["speakers"] or
                        target.get("check_name") and target["check_name"] not in prior[old]["speakers"]):
                    log["reason"]="原页出现被引者，复查仍未区分论点归属。"
                else:
                    log.update(status="model_correspondence",prior=old,proposal_hash=digest(drafts[int(old[1:])][1]))
                continue
            if repair_roles and role.contradictory_role(d):
                repaired, role_receipt = role.repair_role(run, config, lease, d, people, segments)
                if role_receipt:
                    log["role_artifact_id"] = role_receipt
                if repaired is None:
                    log["reason"] = "原文未能确认这句话的发言者。"
                    continue
                d = repaired
            try:
                decision = _decision(d,people,segments)
                payload = _candidate(decision,segments,focus,{},run.document_revision_id)
                payload["social_context"] = validate(payload["social_context"],run.document_revision,run.created_by,evidence_map(payload["evidence"]))
                if (unsupported_quantity(payload) or target.get("check_speaker") and not payload["unresolved_names"]
                        or target.get("check_name") and target["check_name"] not in payload["unresolved_names"]):
                    raise ValidationError("复查未证实数值或被引人的归属。")
                if action=="fix" and old in fixes and fixes[old][1]!=payload:
                    del fixes[old]
                    conflicting_fixes.add(old)
                    for previous in receipts:
                        if previous.get("prior")==old and previous["status"]=="fix":
                            previous.update(status="unresolved",reason="对同一候选给出了不同修订。")
                if action=="fix" and old in conflicting_fixes:
                    raise ValidationError("对同一候选给出了不同修订。")
            except ValidationError as exc:
                log["reason"]=str(exc)
                continue
            trace={"review_artifact_id":receipt_id,"response_index":idx,"target_id":key}
            if log.get("role_artifact_id"):
                trace["role_artifact_id"] = log["role_artifact_id"]
            if action=="fix":
                fixes[old]=(artifact,payload,trace)
            else:
                additions.append((artifact,payload,trace))
            log.update(status=action,prior=old,proposal_hash=digest(payload))
    updated = [fixes.get(f"p{i}",row) for i,row in enumerate(drafts)] + additions
    seen = set()
    distinct = []
    for row in updated:
        key = digest(row[1])
        if key not in seen:
            distinct.append(row)
            seen.add(key)
    return distinct, receipts

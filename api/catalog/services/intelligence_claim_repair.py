"""Repair malformed legacy claim fields without asking the model to reread valid claims."""
from copy import deepcopy
from dataclasses import replace

from rest_framework.exceptions import ValidationError

from catalog.services.knowledge_sources import digest

VERSION = "source-bound-claim-repair-v3"
FIELDS = ("time", "region", "population", "research_object", "concept_usage", "other")
STR = {"type": "string"}
PROMPT = ("复核同一窗口的旧陈述。编号只指向本批给定记录。每条给 keep 或 review 决定。"
          "逐个修复坏条件，不从字段碎片猜原意。fields 中每个编号必须解释一次。按给定原文证据写条件；"
          "若碎片确无语义可填 unsupported 并说明理由。若实质条件、命题或归属无法从证据恢复则整条 review，说明原因。"
          "仅补原先空缺的 text 或 predicate，其余原样保留。禁止改变主张者、语气、否定或证据立场。修复条件 value 和 keep 的 anchor 均须逐字摘自本条 evidence.exact。")


def obj(fields):
    return {"type":"object", "properties":fields, "required":list(fields), "additionalProperties":False}


FIX = obj({"id":STR, "field":{"enum":[*FIELDS, "unsupported"]}, "value":STR, "reason":STR})
DECISION = obj({"id":STR, "action":{"enum":["keep", "review"]}, "reason":STR, "anchor":STR, "text":STR, "predicate":STR,
                "fixes":{"type":"array", "items":FIX}})
SCHEMA = obj({"decisions":{"type":"array", "items":DECISION}})


def damaged_fields(claim):
    conditions = claim.get("conditions", {})
    if not isinstance(conditions, dict):
        return {"f0":{"key":"conditions", "value":conditions}}
    return {f"f{i}":{"key":k, "value":v} for i,(k,v) in enumerate(conditions.items())
            if k not in FIELDS or not isinstance(v,str)}


def apply(claim, decision, damaged):
    if decision["action"] == "review":
        if not decision["reason"].strip():
            raise ValidationError("待复核陈述缺少具体原因。")
        return None
    originals = [row["exact"] for row in claim["evidence"]]
    if not decision["anchor"].strip() or not any(decision["anchor"] in text for text in originals):
        raise ValidationError("修复决定没有引用本条陈述内可回查的原文。")
    result = deepcopy(claim)
    conditions = result.get("conditions", {})
    result["conditions"] = {k:v for k,v in conditions.items() if k in FIELDS and isinstance(v,str)} if isinstance(conditions,dict) else {}
    fixes = decision["fixes"]
    if len(fixes) != len(damaged) or {f["id"] for f in fixes} != set(damaged):
        raise ValidationError("旧条件字段没有逐项处理。")
    unresolved = False
    for f in fixes:
        if not f["reason"].strip():
            raise ValidationError("修复条件缺少来源解释。")
        if f["field"] == "unsupported":
            # Only an empty key and an empty value can be discarded as formatting.
            fragment = damaged[f["id"]]
            unresolved |= bool(str(fragment["key"]).strip() or str(fragment["value"]).strip())
            continue
        field, value = f["field"], f["value"].strip()
        if field not in FIELDS or not value or not any(value in text for text in originals):
            raise ValidationError("修复条件的字段或内容无效。")
        prior = result["conditions"].get(field, "")
        if value != prior:
            result["conditions"][field] = prior + "\n" + value if prior else value
    if unresolved:
        return None
    for key in ("text","predicate"):
        if not (result.get(key) or "").strip():
            result[key] = decision[key].strip()
    return result


def archive(run, receipt, lease, code):
    from catalog.services.intelligence import _guard
    from django.db import transaction
    unit = receipt.unit + ":superseded:" + receipt.output_hash[:12]
    with transaction.atomic():
        _guard(run, lease, lock=True)
        values = {k:getattr(receipt,k) for k in ("cache_key","schema_version","input_manifest","execution_request",
                  "output","output_hash","usage","elapsed_ms","model_identity","executor_id")}
        saved,_ = run.artifacts.get_or_create(stage=2,unit=unit,defaults={**values,"status":"superseded","error":{"code":code}})
        if saved.output_hash != digest(saved.output) or saved.input_manifest != receipt.input_manifest:
            raise ValidationError("历史分析归档与原始收据不一致。")
        return saved


def analysis_keys(config, data):
    from catalog.services import intelligence as engine
    from catalog.services.intelligence_provider import prepare_call

    compatible, legacy = set(), set()
    for compact in (True, False):
        call = prepare_call(config, 2, engine.ANALYSIS_PROMPT, data, engine.ANALYSIS_SCHEMA, compact_wire=compact)
        key = engine._model_call_key(2, data, engine.ANALYSIS_PROMPT, engine.ANALYSIS_SCHEMA, config, call)
        keys = {key, digest([key, "analysis-validator-repair-v1"])}
        compatible.update(keys)
        if not compact:
            legacy = keys
    return compatible, legacy


def derived_key(keys, source, alternate, header=None):
    parts = [VERSION, SCHEMA, PROMPT, sorted(keys), source, alternate]
    if header is not None:
        parts.append(header)
    return digest(parts)


def verified_key(receipt, keys, archives):
    if receipt.cache_key in keys:
        return True
    meta = receipt.output.get("claim_repair", {})
    source, alternate = meta.get("source_hash"), meta.get("alternate_hash")
    if not source or receipt.cache_key != derived_key(keys, source, alternate, meta.get("header_hash")):
        return False
    for checksum in (source, alternate):
        if checksum is not None:
            record = archives.get((receipt.unit, checksum))
            if (not record or record.input_manifest != receipt.input_manifest or record.cache_key not in keys
                    or digest(record.output) != checksum):
                return False
    if meta.get("header_hash"):
        header = archives.get((meta.get("header_unit"), meta["header_hash"]))
        if (header is None or header.output_hash != digest(header.output)
                or header.input_manifest.get("source_hash") != source
                or header.input_manifest.get("ranges") != receipt.input_manifest.get("ranges")):
            return False
    return True


def source_archives(run):
    if not hasattr(run, "_analysis_archives"):
        run._analysis_archives = {(a.unit.split(":superseded:")[0], a.output_hash):a
            for a in run.artifacts.filter(stage=2, status="superseded", unit__startswith="window:")}
        run._analysis_archives.update({(a.unit, a.output_hash):a for a in
            run.artifacts.filter(stage=2, status__in=["succeeded","empty"], unit__startswith="claim-fix:header:")})
    return run._analysis_archives


def repair_window(run, unit, data, config, lease):
    from catalog.services import intelligence as engine
    from catalog.services.intelligence_provider import fits_input
    if not hasattr(run, "_prior_analysis"):
        run._prior_analysis = {}
        saved = run.artifacts.filter(stage=2, status__in=["empty","succeeded","superseded"]).order_by("created_at")
        for a in saved:
            if a.unit.startswith("window:"):
                run._prior_analysis.setdefault(a.unit.split(":superseded:")[0], []).append(a)
    records = run._prior_analysis.get(unit, ())
    if not records:
        return
    own = next((a for a in records if a.unit == unit), None)
    compatible, legacy = analysis_keys(config, data)
    if own and own.cache_key in legacy and own.input_manifest == data and own.output_hash == digest(own.output):
        try:
            engine.validate_analysis(own.output,data["ranges"])
        except ValidationError:
            pass
        else:
            return own
    for prior in records:
        if prior.cache_key not in compatible or prior.input_manifest != data:
            continue
        if prior.output_hash != digest(prior.output):
            raise ValidationError("历史分析内容哈希不符。")
        try:
            engine.validate_analysis(prior.output,data["ranges"])
        except ValidationError:
            pass
        else:
            continue
        claims = prior.output.get("assertions", [])
        tasks, invalid_sources = {}, {}
        for index,claim in enumerate(claims):
            stripped = {**claim,"text":"占位","predicate":"占位","conditions":{}}
            try:
                engine.validate_analysis({"assertions":[stripped]},data["ranges"])
            except (KeyError, TypeError, ValidationError):
                invalid_sources[index] = "旧陈述的证据与固定修订不匹配，原条目保留在归档中。"
                continue
            fields = damaged_fields(claim)
            if fields or not (claim.get("text") or "").strip() or not (claim.get("predicate") or "").strip():
                tasks[str(index)] = {"id":str(index),"original":claim,"fields":fields}
        if prior.unit == unit:
            prior = archive(run, prior, lease, "invalid_under_current_validator")
        alternate = next((a for a in records if a.error.get("code") == "whole_window_alternative"
                          and a.input_manifest == data and a.cache_key in compatible), None)
        if own and own.cache_key in compatible and own.output_hash != prior.output_hash and own.status in ("empty","succeeded"):
            alternate = archive(run,own,lease,"whole_window_alternative")
        header_receipt = None
        try:
            engine.validate_analysis({**prior.output,"assertions":[]},data["ranges"])
            header = prior.output
        except ValidationError:
            if alternate:
                engine.validate_analysis(alternate.output, data["ranges"])
                header = alternate.output
            else:
                # Repair the summary independently. A damaged summary cannot
                # justify regenerating or splitting already grounded claims.
                header_keys = ("summary", "questions", "methods", "limitations", "argument_role")
                schema = obj({k:engine.ANALYSIS_SCHEMA["properties"][k] for k in header_keys})
                prompts = "仅依据给定修订原文修复窗口摘要。按字段保存问题、方法、限制和论证作用，保留作者与引述者的区分。缺少依据的可选项目留空。"
                source = {"source_hash":prior.output_hash, **{k:data[k] for k in ("revision","work_title","chapter_path","ranges")}}
                header_unit = "claim-fix:header:" + digest(source)
                bounded = replace(config, max_output_tokens=min(config.max_output_tokens, 1024))
                from ingestion.services.ai_client import AIOutputLimit
                try:
                    header_receipt = engine._model_artifact(run,2,header_unit,source,prompts,schema,bounded,lease,
                        validate=lambda h:engine.validate_analysis(h,data["ranges"]))
                except AIOutputLimit as exc:
                    raise ValidationError("旧窗口摘要仍需修复，既有陈述与精确引文保存在原收据。") from exc
                header = header_receipt.output
        derived = derived_key(compatible, prior.output_hash, alternate.output_hash if alternate else None,
                              header_receipt.output_hash if header_receipt else None)
        if own and own.cache_key == derived and own.output_hash == digest(own.output):
            engine.validate_analysis(own.output,data["ranges"])
            return own
        packet = {"revision":data["revision"],"work_title":data["work_title"],"chapter_path":data["chapter_path"],
                  "ranges":data["ranges"],"entities":prior.output.get("entities",[]),"original_hash":prior.output_hash}
        decisions = {}
        def batch(items):
            source = {**packet,"claims":items}
            constrained = deepcopy(SCHEMA)
            answers = constrained["properties"]["decisions"]
            answers.update(minItems=len(items),maxItems=len(items))
            properties = answers["items"]["properties"]
            properties["id"] = {"type":"string","enum":[item["id"] for item in items]}
            properties["fixes"]["maxItems"] = max(len(item["fields"]) for item in items)
            for name,limit in (("reason",140),("anchor",100),("text",400),("predicate",64)):
                properties[name] = {"type":"string","maxLength":limit}
            if all(item["original"].get("text","").strip() for item in items):
                properties["text"] = {"const":""}
            if all(item["original"].get("predicate","").strip() for item in items):
                properties["predicate"] = {"const":""}
            fix = properties["fixes"]["items"]["properties"]
            fix["reason"] = {"type":"string","maxLength":100}
            fix["value"] = {"type":"string","maxLength":150}
            fix["id"] = {"type":"string","pattern":"^f[0-9]+$"}
            demand = 256 + 320*len(items) + 120*sum(len(item["fields"]) for item in items)
            bounded = replace(config,max_output_tokens=min(config.max_output_tokens,demand))

            def verify(answer):
                rows = answer["decisions"]
                if len(rows)!=len(items) or {d["id"] for d in rows}!={item["id"] for item in items}:
                    raise ValidationError("旧陈述的修复决定缺失或重复。")
                for d in rows:
                    item = tasks[d["id"]]
                    value = apply(item["original"],d,item["fields"])
                    if value is not None:
                        engine.validate_analysis({"assertions":[value]},data["ranges"])
            if not fits_input(bounded,PROMPT,source,constrained):
                if len(items)==1:
                    raise ValidationError("单条旧陈述和必要原文超过修复预算。")
                middle=len(items)//2
                batch(items[:middle])
                batch(items[middle:])
                return
            from ingestion.services.ai_client import AIInvalidOutput
            try:
                artifact = engine._model_artifact(run,2,"claim-fix:"+digest(source),source,PROMPT,constrained,bounded,lease,validate=verify)
            except (AIInvalidOutput, ValidationError) as exc:
                engine._guard(run, lease)
                if len(items)>1:
                    middle=len(items)//2
                    batch(items[:middle])
                    batch(items[middle:])
                    return
                failed = run.artifacts.filter(stage=2,unit="claim-fix:"+digest(source),status="failed").first()
                if not failed:
                    raise
                decisions[items[0]["id"]] = ({"id":items[0]["id"],"action":"review",
                    "reason":"逐字段修复未通过原文校验：" + str(exc)[:320], "fixes":[]}, failed.cache_key)
                return
            decisions.update({d["id"]:(d,artifact.output_hash) for d in artifact.output["decisions"]})
        if tasks:
            batch(list(tasks.values()))
        result = deepcopy(prior.output)
        if header is not prior.output:
            for field in ("summary","argument_role","limitations","questions","methods"):
                if field in header:
                    result[field] = deepcopy(header[field])
                else:
                    result.pop(field,None)
        final, ledger, unresolved = [], [], []
        for i,claim in enumerate(claims):
            idx=str(i)
            if i in invalid_sources:
                ledger.append({"index":i, "action":"review", "reason":invalid_sources[i],
                               "receipt":prior.output_hash, "requires_review":True})
                continue
            if idx not in tasks:
                final.append(claim)
                continue
            decision,checksum=decisions[idx]
            value=apply(claim,decision,tasks[idx]["fields"])
            ledger.append({"index":i, "action":"review" if value is None else "keep", "model_action":decision["action"],
                           "reason":decision["reason"], "fields":decision["fixes"], "receipt":checksum,
                           "requires_review":value is None})
            if value is None:
                unresolved.append(claim)
            if value is not None:
                final.append(value)
        result["assertions"]=final
        result["claim_repair"]={"source_hash":prior.output_hash, "decisions":ledger,
            "alternate_hash":alternate.output_hash if alternate else None, "alternate_assertions":[]}
        if header_receipt:
            result["claim_repair"].update(header_unit=header_receipt.unit, header_hash=header_receipt.output_hash)
        if alternate:
            if alternate.output_hash != digest(alternate.output):
                raise ValidationError("替代输出归档哈希不符。")
            engine.validate_analysis(alternate.output,data["ranges"])
            for field in ("assertions","entities"):
                seen={digest(item) for item in result[field]}
                for number, item in enumerate(alternate.output.get(field,[])):
                    if field == "assertions":
                        # A paraphrase at the same source can repeat a quarantined claim
                        # even when its spelling or condition has changed. Keep it in
                        # the immutable alternate and route that overlap to review.
                        overlaps = any(old.get("text") == item.get("text") or
                            any(a["page_number"] == b["page_number"] and a["start"] < b["end"]
                                and b["start"] < a["end"] for a in old["evidence"] for b in item["evidence"])
                            for old in unresolved)
                        state = "review" if overlaps else "duplicate" if digest(item) in seen else "included"
                        result["claim_repair"]["alternate_assertions"].append({"index":number,"action":state})
                        if overlaps:
                            continue
                    if digest(item) not in seen:
                        result[field].append(item)
                        seen.add(digest(item))
        engine.validate_analysis(result,data["ranges"])
        return engine._save_artifact(run,2,unit,data,result,cache_key=derived,config=config,lease=lease)

"""A bounded second reading when the first model output cannot identify its speaker."""
import re
from dataclasses import replace

from rest_framework.exceptions import ValidationError

from catalog.services.intelligence_provider import fits_input
from catalog.services.knowledge_sources import digest
from ingestion.services.ai_client import AIInvalidOutput

VOICE_PROMPT = (
    "核对原文是谁在说什么。drafts 是上一步不能确定归属的草稿，不要照抄其中的错误。"
    "按原文给能确定归属的草稿生成独立中文命题，保留比较方向、限制和例外。可另外补一条确有证据而遗漏的被引论点，id选NEW。"
    "AUTHOR指本文作者。作者自己的论证用voice=author，outer=AUTHOR，inner=NONE。"
    "作者转述他人的观点用reports，作者自己解读他人的研究用interprets；两者outer均选被引学者的编号。"
    "被引学者又引了另一人时inner才选下一层编号。该人名必须出现在自己引用的原句中。"
    "附近出现一个姓名，不表示整段主张归此人。无法判断就省略草稿，勿猜。cites包括实质证据和明确归属的句段。"
    "focus选命题的核心句。condition写原文明确需要的条件、比较范围或例外，cond_cite选它所在原句。"
    "缺年份不补数，不改方向，不将末句残文当作结论。"
)
SIGNAL = re.compile(r"认为|所说|指出|转引|所讲|教授|\bcited\b|\baccording to\b", re.I)
LITERAL_NAME = re.compile(r"(?:^|[，。；！？,;])([\u3400-\u9fff]{2,5})等人在|(?:犹如|正如)([\u3400-\u9fff]{2,6}?)所(?:讲|说|言)")


def spelling(name):
    if re.fullmatch(r"[\u3400-\u9fff\s·]{2,30}", name):
        return re.sub(r"\s+", "", name)
    return " ".join(name.split())


def mentions(name, source):
    if re.fullmatch(r"[\u3400-\u9fff·]{2,30}", name):
        return name in re.sub(r"\s+", "", source)
    return name in " ".join(source.split())


def source_names(people, segments):
    excerpts = [v["exact"] for v in segments.values()]
    verified = [name for name in people if any(mentions(name, text) for text in excerpts)]
    for text in excerpts:
        for m in LITERAL_NAME.finditer(re.sub(r"\s+", "", text)):
            verified.append(m.group(1) or m.group(2))
    return {f"n{i}": name for i, name in enumerate(dict.fromkeys(verified))}


def _schema(ids, focus, refs, people):
    def enum(keys):
        return {"type": "string", "enum": list(keys)}

    def obj(**props):
        return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}

    text = {"type": "string"}
    claim = obj(id=enum([*ids, "NEW"]), text=text, focus=enum(focus),
                cites={"type": "array", "items": enum(refs), "minItems": 1, "maxItems": 10},
                voice=enum(["author", "reports", "interprets"]), outer=enum(["AUTHOR", *people]),
                inner=enum(["NONE", *people]), condition=text, cond_cite=enum(["NONE", *refs]))
    return obj(claims={"type": "array", "items": claim, "maxItems": min(7, len(ids)+1)})


def _decision(item, people, segments):
    main = item["focus"]
    keys = list(dict.fromkeys([main, *item["cites"]]))
    if any(k not in segments for k in keys):
        raise ValidationError("归属复读引用了窗外原文。")
    who, inner, voice = item["outer"], item["inner"], item["voice"]
    if (voice == "author") != (who == "AUTHOR") or who == "AUTHOR" and inner != "NONE":
        raise ValidationError("发言人与原句中的转述层次不一致。")
    frames = [{"parent": 0, "speaker": "AUTHOR", "mode": "paraphrase" if voice == "reports" else "author_analysis",
               "stance": "uncommitted", "cite": main}]
    for key in (who, inner):
        if key in {"AUTHOR", "NONE"}:
            continue
        if key not in people or (key == inner and inner == who):
            raise ValidationError("无法区分被引研究者。")
        name = people[key]
        cited = next((k for k in keys if mentions(name, segments[k]["exact"])), None)
        if cited is None:
            raise ValidationError("归属复读所引证据中缺少该发言者。")
        frames.append({"parent": len(frames), "speaker": name, "mode": "paraphrase",
                       "stance": "uncommitted", "cite": cited})
    qualifiers = []
    if item["condition"].strip():
        if item["cond_cite"] not in segments:
            raise ValidationError("归属复读中的限定缺少原句。")
        qualifiers.append({"kind": "scope", "text": item["condition"], "cite": item["cond_cite"]})
    return {"text": item["text"], "focus": main, "cites": keys, "frames": frames, "qualifiers": qualifiers}


def reread(run, config, lease, source_data, segments, people, pending, accepted, first_hash):
    from catalog.services.intelligence import _model_artifact
    ids = {f"d{index}": index for index, _ in pending}
    data = {"source_pass_sha": first_hash, "revision": source_data["revision"], "source_artifact": source_data["source_artifact"],
            "protocol": "stl-attribution-reread-v1", "focus": source_data["focus"], "nearby": source_data["nearby"],
            "sources": source_data["sources"], "people": people, "accepted": accepted,
            "drafts": [{"id": f"d{i}", "text": d["text"], "focus": d["focus"]} for i, d in pending]}
    schema = _schema(ids, data["focus"], segments, people)
    bounded = replace(config, max_output_tokens=min(config.max_output_tokens, 1600))
    if not fits_input(bounded, VOICE_PROMPT, data, schema):
        return [], ["归属复读输入超过预算。"]
    try:
        receipt = _model_artifact(run, 5, "claim-voice:" + digest(data), data, VOICE_PROMPT, schema, bounded, lease)
    except AIInvalidOutput as exc:
        return [], [str(exc)]
    results, seen, errors = [], set(), []
    decisions = receipt.output["claims"]
    for i, item in enumerate(decisions):
        key = item["id"]
        if key in seen or (key != "NEW" and key not in ids):
            errors.append("复读返回重号或不存在的草稿。")
            continue
        seen.add(key)
        try:
            decision = _decision(item, people, segments)
        except ValidationError as exc:
            errors.append(str(exc))
            continue
        results.append((ids.get(key), decision, {"review_artifact_id": str(receipt.pk), "response_index": i}))
    return results, errors

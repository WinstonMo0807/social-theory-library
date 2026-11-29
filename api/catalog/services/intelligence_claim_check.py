"""Draft claims from bounded source passages, preserving exact text and attribution."""
import re
import unicodedata
from collections import defaultdict
from dataclasses import replace

from rest_framework.exceptions import ValidationError

from catalog.services.intelligence_provider import fits_input
from catalog.services.intelligence_social import CODEBOOK_IDENTITY, validate
from catalog.services.knowledge_sources import digest
from catalog.services.social_semantics import SCHEMA_VERSION, SPEECH_MODES, STANCES, evidence_map
from ingestion.services.ai_client import AIInvalidOutput

SOURCE_PROTOCOL = "evidence_check_v3"
PROTOCOL = "evidence_check_v4"


class AttributionReview(ValidationError):
    """The literal source is usable but its speaker needs a second reading."""

PROMPT = (
    "你是学术文献编纂员。仅阅读编号原文，正文焦点 focus 是新命题的依据，nearby 仅供补足归属、限定或跨句关系。"
    "忠实概括焦点中的独立主要论点。区别作者的概括、他人的观点、反例和作者的补充。能明确的命题各写一条；"
    "多项列举可合为一条并列全。保留否定、尚未、可能、先后、地点、比较方向。残缺数字和截断的结论不得猜测。"
    "只从原文取证，不补作者未说的因果，不把被讨论的概念当发言者。text用中文写完整、可独立引用的学术命题，"
    "不要写『作者指出了问题』等提要。cites按需列出共同支持整条命题的编号，其中至少一个来自focus。"
    "frames从本文作者 AUTHOR 开始。作者自己的论证只需此一层；转述他人则另添子层，speaker优先用提供的人员编号，"
    "也可逐字抄出现的称谓；父层序号从1起，根的parent为0。二手引用经谁转引、原研究者是谁要分层，同层多位并列。"
    "scope或condition写实际适用条件；negation、exception、modality写其作用对象。每项引用对应句。"
    "不要把作者的转述写作直接引语，或将学者提及等同于学者主张。认不清归属或关键条件时写入unresolved。"
    "纯题头、页码、无结论残句可返回空数组。每条文字简明。"
)
PERIOD = re.compile(r"(?:[0-9]{1,4}|[零〇一二三四五六七八九十百千两]{1,7})\s*(?:世纪|年代)")
YEAR = re.compile(r"(?<!\d)(?:1\d{3}|20\d{2})(?!\d)")
BROKEN_DATE = re.compile(r'(?:[0-9０-９]+\s*["#$@!%]+|["#$@!%]{2,}[0-9０-９]*)\s*年')
END = re.compile(r'[。！？；]+[”’」』]*|[.!?](?=\s|$)')
SECONDARY = re.compile(
    r"\((?P<originals>[^();]+?),\s*(?:(?:both|all)\s+)?"
    r"cited\s+(?:in|by)\s+(?P<via>[^();]+?)\)", re.I)
BIB_NAME = re.compile(r"[A-ZÀ-ÖØ-Þ][\w.'’\-]*(?:[ \t]+(?:\[[^\]\n]+\]|[A-ZÀ-ÖØ-Þ][\w.'’\-]*))*[ \t]+(?:1\d{3}|20\d{2})[a-z]?")


def _citations(text):
    """Only unambiguous author/year lists with an explicit secondary-citation marker."""
    match = SECONDARY.search(text)
    if not match or len(list(SECONDARY.finditer(text))) != 1:
        return None
    originals = [part.strip() for part in re.split(r"\s*,\s*", match["originals"])]
    via = match["via"].strip()
    if originals and all(BIB_NAME.fullmatch(part) for part in [*originals, via]):
        return via, originals
    return None


def _sentences(row):
    if row["kind"] in {"footnote", "running_header", "page_number"}:
        return []
    text, start = row["text"], 0
    result = []
    for end in [m.end() for m in END.finditer(text)] + [len(text)]:
        fragment = text[start:end]
        left, right = len(fragment) - len(fragment.lstrip()), len(fragment.rstrip())
        if right > left and re.search(r"[\u3400-\u9fffA-Za-z]", fragment):
            result.append({"page_number": row["page_number"], "start": row["start"] + start + left,
                           "end": row["start"] + start + right, "exact": fragment[left:right]})
        start = end
    return result


def _key(segment):
    return segment["page_number"], segment["start"], segment["end"]


def _schema(focus, all_ids):
    def obj(**fields):
        return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}

    def arr(item, lo, hi):
        return {"type": "array", "items": item, "minItems": lo, "maxItems": hi}

    def enum(values):
        return {"type": "string", "enum": list(values)}

    text = {"type": "string"}
    ref = enum(all_ids)
    frame = obj(parent={"type": "integer", "minimum": 0, "maximum": 7}, speaker=text,
                mode=enum(sorted(SPEECH_MODES)), stance=enum(sorted(STANCES)), cite=ref)
    qualifier = obj(kind=enum(["condition", "scope", "negation", "exception", "modality"]), text=text, cite=ref)
    claim = obj(text=text, focus=enum(focus), cites=arr(ref, 1, 12), frames=arr(frame, 1, 8),
                qualifiers=arr(qualifier, 0, 6))
    return obj(claims=arr(claim, 0, 6), unresolved=arr(text, 0, 6))


def _candidate(decision, segments, focus, names, revision_id, *, printed_dates=()):
    from catalog.services.intelligence_claim_voice import mentions
    sentence = decision["text"].strip()
    keys = list(dict.fromkeys([decision["focus"], *decision["cites"]]))
    if not sentence or decision["focus"] not in focus or any(key not in segments for key in keys):
        raise ValidationError("命题或焦点证据不在原文窗口内。")
    frame_rows, qualifiers = decision["frames"], decision["qualifiers"]
    for item in [*frame_rows, *qualifiers]:
        if item["cite"] not in segments:
            raise ValidationError("限定或归属引用了窗口外的文字。")
        if item["cite"] not in keys:
            keys.append(item["cite"])
    evidence = [{"stance": "supports" if key in decision["cites"] or key == decision["focus"] else "context",
                 "segments": [segments[key]]} for key in keys]
    local = {key: f"e{i}" for i, key in enumerate(keys)}
    main_keys = list(dict.fromkeys([decision["focus"], *decision["cites"]]))
    main_text = " ".join(segments[key]["exact"] for key in main_keys)
    def numbers(t):
        normalized = unicodedata.normalize("NFKC", t)
        return set(YEAR.findall(normalized)) | {"".join(p.split()) for p in PERIOD.findall(normalized)}
    for value in [sentence, *(q["text"] for q in qualifiers)]:
        if BROKEN_DATE.search(value):
            raise ValidationError("候选保留了不可读的时间文字，需核对原页。")
    verified_dates = set()
    for proof in printed_dates:
        if not any(seg["page_number"] == proof["page"] and seg["start"] <= proof["start"] < proof["end"] <= seg["end"]
                   for seg in (segments[key] for key in main_keys)):
            raise ValidationError("图像上的年代与这句话的原页位置不符。")
        verified_dates.update(numbers(proof["reading"]))
    if not numbers(sentence) <= numbers(main_text) | verified_dates:
        raise ValidationError("命题中的年份、世纪或年代未在其原文依据中出现。")
    frames, named = [], []
    if not frame_rows or frame_rows[0]["speaker"] not in {"AUTHOR", "本文作者"} or frame_rows[0]["parent"] != 0:
        raise AttributionReview("缺少本文作者的叙述层。")
    focus_key = decision["focus"]
    cited = _citations(segments[focus_key]["exact"])
    chain = (focus_key, cited) if cited else None
    if chain and re.search(r'[“”「」『』"]', segments[focus_key]["exact"]):
        raise ValidationError("二手引文内有带引号的文字，须区分引语与转述的边界。")
    if chain:
        # The syntax fixes bibliographic roles for this cited finding only. The model
        # cannot substitute the intermediary as the original field researcher.
        citation_key, (via, originals) = chain
        frame_rows = [{"parent": 0, "speaker": "AUTHOR", "mode": "paraphrase", "stance": "uncommitted", "cite": citation_key},
                      {"parent": 1, "speaker": via, "mode": "paraphrase", "stance": "uncommitted", "cite": citation_key},
                      *({"parent": 2, "speaker": who, "mode": "paraphrase", "stance": "uncommitted",
                         "cite": citation_key} for who in originals)]
    for i, frame in enumerate(frame_rows, 1):
        parent, key = frame["parent"], frame["cite"]
        who = names.get(frame["speaker"], frame["speaker"]).strip()
        if type(parent) is not int or not (parent == 0 if i == 1 else 0 < parent < i):
            raise AttributionReview("发言者的引述层次无效。")
        if frame["mode"] == "unknown" or frame["stance"] == "unknown":
            raise AttributionReview("命题仍有归属或态度待判断。")
        frame_refs = [local[key]]
        if i > 1:
            if who in {"AUTHOR", "UNKNOWN", "本文作者", "未明"} or not who:
                raise AttributionReview("转述对象没有可核的原文称谓。")
            mention = next((k for k in [key, *keys] if mentions(who, segments[k]["exact"])), None)
            if not mention:
                raise AttributionReview("所引文字未出现指定发言者。")
            if local[mention] not in frame_refs:
                frame_refs.append(local[mention])
            named.append(who)
        reason = "本文作者" if i == 1 else who
        if chain:
            reason += "转述该项研究" if i == 1 else ("转引下列研究" if i == 2 else "，所引原研究")
        frames.append({"id": f"a{i}", "parent_id": f"a{parent}" if parent else None, "proposition_id": "claim",
                       "speech_mode": frame["mode"], "stance": frame["stance"], "reason": reason,
                       "semantic_status": "supported", "evidence": frame_refs})
    conditions = []
    verified = []
    for i, q in enumerate(qualifiers, 1):
        key = q["cite"]
        if not q["text"].strip() or not numbers(q["text"]) <= numbers(segments[key]["exact"]):
            raise ValidationError("限定条件为空或含原文未载的年份。")
        conditions.append(q["text"])
        verified.append({"id": f"q{i}", "target_id": "claim", "kind": q["kind"], "text": segments[key]["exact"],
                         "scope": q["text"], "semantic_status": "supported", "evidence": [local[key]]})
    reading = {"schema_version": SCHEMA_VERSION, "codebook": CODEBOOK_IDENTITY, "source_revision_id": str(revision_id),
               "context_evidence": [local[k] for k in main_keys], "processing_status": "complete",
               "semantic_status": "supported", "unresolved_reason": "", "attributions": frames,
               "qualifiers": verified, "usages": [], "classifications": []}
    return {"text": sentence, "predicate": "", "category": "proposition", "direction": "directed",
            "expression": "paraphrase" if named else "author_claim", "participants": [],
            "unresolved_names": list(dict.fromkeys(named)),
            "unresolved_participants": [{"role": "quoted", "label": n} for n in dict.fromkeys(named)],
            "conditions": {"scope": "；".join(conditions)} if conditions else {}, "evidence": evidence,
            "social_context": reading}


QUANTITY = re.compile(r"(?<![0-9.])([0-9]+(?:\.[0-9]+)?)\s*(亿元|万元|元|岁|公里|平方米|%)")


def unsupported_quantity(payload):
    def quantities(text):
        text = unicodedata.normalize("NFKC", text)
        return set(QUANTITY.findall(text))

    evidence = evidence_map(payload["evidence"])
    keys = payload["social_context"]["context_evidence"]
    exact = " ".join(s["exact"] for k in keys for s in evidence[k]["segments"])
    missing = quantities(payload["text"]) - quantities(exact)
    return "、".join(number + unit for number, unit in sorted(missing))


def compile_windows(run, analyses, config, lease, *, reconcile=False, recheck_log=None):
    from catalog.services.intelligence import _model_artifact

    from . import intelligence_claim_voice as voice

    people = list(dict.fromkeys(voice.spelling(e["label"]) for a in analyses for e in a.output.get("entities", [])
                                 if e["kind"] == "person" and e["label"]))
    windows = [[s for r in a.input_manifest.get("ranges", ()) for s in _sentences(r)] for a in analyses]
    by_page = defaultdict(dict)
    for artifact, window in zip(analyses, windows):
        group = tuple(artifact.input_manifest.get("chapter_path") or ())
        for segment in window:
            by_page[group, segment["page_number"]][_key(segment)] = segment
    pages = dict(run.document_revision.page_snapshots.filter(
        page_number__in={s["page_number"] for w in windows for s in w}).values_list("page_number", "text"))
    proposed, held, seen = [], [], set()
    for artifact, window in zip(analyses, windows):
        window_start = len(proposed)
        if not window:
            if artifact.output.get("assertions"):
                held.append({"source_artifact_id": str(artifact.pk), "source_output_hash": artifact.output_hash,
                             "reason": "已有抽取但原文窗口没有可供核对的句段。"})
            continue
        if any(s["page_number"] not in pages or s["start"] < 0
               or pages[s["page_number"]][s["start"]:s["end"]] != s["exact"] for s in window):
            held.append({"source_artifact_id": str(artifact.pk), "source_output_hash": artifact.output_hash,
                         "reason": "窗口文字与正文修订不一致，须重新核原文。"})
            continue
        chapter = tuple(artifact.input_manifest.get("chapter_path") or ())
        context = []
        occupied = {_key(segment) for segment in window}
        for boundary, previous in [(window[0], True), (window[-1], False)]:
            page = pages[boundary["page_number"]]
            for s in by_page[chapter, boundary["page_number"]].values():
                if _key(s) in occupied:
                    continue
                start, end = ((s["end"], boundary["start"]) if previous else (boundary["end"], s["start"]))
                if (0 <= end - start <= 8 and not page[start:end].strip()
                        and page[s["start"]:s["end"]] == s["exact"]):
                    context.append(s)
        segments = {f"s{i}": s for i, s in enumerate([*window, *context])}
        focus = list(segments)[:len(window)]
        text = " ".join(s["exact"] for s in segments.values())
        local_people = dict.fromkeys(e["label"] for e in artifact.output.get("entities", [])
                               if e["kind"] in {"person", "scholar", "author"} and e["label"] in text)
        names = {f"P{i}": name for i, name in enumerate(local_people)}
        data = {"protocol": SOURCE_PROTOCOL, "revision": str(run.document_revision_id), "source_artifact": str(artifact.pk),
                "source_hash": artifact.output_hash, "chapter": chapter, "names": names, "focus": focus,
                "nearby": list(segments)[len(window):], "sources": {k: s["exact"] for k, s in segments.items()}}
        schema = _schema(focus, segments)
        bounded = replace(config, max_output_tokens=min(config.max_output_tokens, 2100))
        receipt = None
        def review(reason, item=None):
            held.append({"source_artifact_id": str(artifact.pk), "source_output_hash": artifact.output_hash,
                         "review_artifact_id": str(receipt.pk) if receipt else None,
                         "reason": str(reason), "original": item, "reading_evidence": list(segments.values())})
        if not fits_input(bounded, PROMPT, data, schema):
            review("原文超过本次模型输入预算。")
            continue
        try:
            receipt = _model_artifact(run, 5, "claim-check:" + digest(data), data, PROMPT, schema, bounded, lease)
        except AIInvalidOutput as exc:
            review(exc)
            continue
        if not receipt.output["claims"] and not receipt.output["unresolved"] and artifact.output.get("assertions"):
            review("此窗口原有陈述，重新阅读后没有产生候选或缺口说明。")
        for reason in receipt.output["unresolved"]:
            review(reason)
        pending, accepted = {}, []
        def save(item, trace):
            payload = _candidate(item, segments, focus, names, run.document_revision_id)
            payload["social_context"] = validate(payload["social_context"], run.document_revision, run.created_by,
                                                 evidence_map(payload["evidence"]))
            key = digest([payload["text"], payload["evidence"]])
            if key not in seen:
                seen.add(key)
                proposed.append((artifact, payload, trace))
            accepted.append({"text": payload["text"], "focus": item["focus"]})

        for index, item in enumerate(receipt.output["claims"]):
            try:
                save(item, {"review_artifact_id": str(receipt.pk), "response_index": index})
            except AttributionReview as exc:
                if reconcile:
                    pending[index] = (item, str(exc))
                else:
                    review(exc, item)
            except ValidationError as exc:
                review(exc, item)
        accepted_focus = {a["focus"] for a in accepted}
        uncovered = [key for key in focus if key not in accepted_focus and voice.SIGNAL.search(segments[key]["exact"])]
        if reconcile and (pending or uncovered):
            people_here = voice.source_names(people, segments)
            results, errors = voice.reread(run, config, lease, data, segments, people_here,
                [(i, item) for i, (item, _) in pending.items()], accepted, receipt.output_hash)
            for error in errors:
                review(error)
            for index, item, trace in results:
                if index is not None:
                    old = pending[index][0]
                    if old["focus"] not in item["cites"] and item["focus"] not in [old["focus"], *old["cites"]]:
                        review("复读结果换成了另一段论点，原草稿仍待核。", item)
                        continue
                try:
                    save(item, trace)
                except ValidationError as exc:
                    review(exc, item)
                else:
                    pending.pop(index, None)
        for item, reason in pending.values():
            review(reason, item)
        if recheck_log is not None:
            from .intelligence_claim_recheck import recheck
            updates, accounting = recheck(run, artifact, config, lease, data, segments, focus,
                                         voice.source_names(people, segments), proposed[window_start:])
            proposed[window_start:] = updates
            recheck_log.extend(accounting)
    return proposed, held

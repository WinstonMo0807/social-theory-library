"""The current form is an editor's question, never independent evidence."""

import re

from rest_framework import serializers

from .intelligent_harness import LOCAL_ONLY, WRITE
from .intelligent_sources import public_line

LABELS = {
    "question": "当前问题",
    "scope": "范围",
    "definition": "定义",
    "identity": "外文名",
    "dates": "生卒年",
    "stage": "当前阶段",
    "description": "说明",
    "argument": "导言",
    "edition": "版本信息",
}


class DraftFact(serializers.Serializer):
    field = serializers.ChoiceField(choices=list(LABELS))
    value = serializers.CharField(max_length=80)
    partial = serializers.BooleanField(default=False)


class Frame(serializers.Serializer):
    section = serializers.CharField(max_length=40)
    tab = serializers.RegexField(r"^[A-Za-z0-9_-]{1,64}$", required=False)
    dirty = serializers.BooleanField()
    facts = DraftFact(many=True, max_length=6)
    total = serializers.IntegerField(min_value=0, max_value=100000)


PRINTING = re.compile(r"第?\s*[零〇一二三四五六七八九十百两0-9]+\s*(?:次\s*印刷|次印|印次|印(?!本))")
EDITION = re.compile(r"(?:第?\s*[一二三四五六七八九十百两0-9]+\s*版|初版|再版|修订版|增订版)")
CONFLATED = re.compile(r"(?:印刷|次印|印次|重印).{0,6}(?:填为|填成|记为|等同|就是|改为|当作|视为)")


def edition_warning(value):
    if PRINTING.search(value or "") and (not EDITION.search(value) or CONFLATED.search(value)):
        return "这条信息说的是印次。请核对版权页的版次，不要按印刷次数填写。"
    return ""


def check_facts(data):
    # Explicit contradictions and source restrictions take priority over model suggestions.
    for fact in (data.get("frame") or {}).get("facts", []):
        field, text = fact["field"], fact["value"]
        if field == "dates":
            years = re.findall(r"(?<!\d)\d{4}(?!\d)", text)
            if len(years) == 2 and years[0] > years[1] and re.search("生.*卒|出生.*逝世|[—-]", text):
                return "出生年晚于逝世年，请先核对年代。"
        if field == "edition" and edition_warning(text):
            return edition_warning(text)
        if field in {"description", "definition", "argument"}:
            if re.search("向量相似|语义相近|语义相似|仅凭相似", text) and re.search("影响|继承|师承|归属|未查到引文", text):
                return "相似性只能提供线索。请查找直接引文或明确的回应，再判断学术关系。"
            if re.search("转引|转述", text) and re.search("只见|原出处不详|未见原文|未核实|未查到原文", text):
                return "目前只见转引。请保留转引来源，找到原典后再核对。"
    return ""


def include_frame(src, data):
    frame = data.get("frame")
    if not frame:
        return
    # Explicitly distinguish active form values from the server's saved snapshot.
    src.stamps.append(["frame", frame])
    prefix = "未保存" if frame["dirty"] else ("任务" if frame.get("tab") == "task" else "当前页")
    extra = frame["total"] - len(data.get("refs", []))
    if extra > 0:
        src.notes.insert(
            0, f"共选了 {frame['total']} 项，本次只核对前 {len(data.get('refs', []))} 项。其余仍待核对。"
        )
    warning = check_facts(data)
    if warning:
        src.notes.insert(0, warning)
        src.local = True
    additions = []
    for item in frame["facts"]:
        field, text = item["field"], item["value"]
        if LOCAL_ONLY.search(text) or WRITE.search(text):
            src.local = True
        label = prefix + " · " + LABELS[field]
        if item["partial"]:
            label += "（节选）"
        # Only questions can leave the library, by explicit consent. A partial field
        # cannot be authorized because its omitted part might change the meaning.
        permitted = (
            field == "question"
            and src.task == "reading"
            and not item["partial"]
            and not src.local
            and public_line(label + "｜" + text)
            and len((label + "｜" + text).encode("utf-16-le")) <= 200
        )
        additions.append(
            dict(
                role="goal" if field == "question" else "local",
                title=label,
                text=text,
                group="",
                url="",
                allowed=permitted,
                draft=True,
            )
        )
        if field in {"definition", "description", "argument"} and re.search(
            "继承|影响了|师承|创立|属于|批判|反驳", text
        ):
            src.notes.insert(0, "说明里有学术归属或影响的判断。请核对双方原文、时间和引述方向。")
    if any(r["role"] == "goal" for r in additions) or any(
        h["kind"] == "goal" and h["value"] != "为两项材料拟一个对读问题" for h in data.get("hints", [])
    ):
        src.rows[:] = [r for r in src.rows if not (r["title"] == "问题" and r["text"].startswith("比较《"))]
    src.rows[:0] = additions

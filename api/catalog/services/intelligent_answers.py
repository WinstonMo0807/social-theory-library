"""Read-only answers. Resolve the subject locally before considering a short public summary."""
import hashlib
import json
import re

from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog import intelligent as ai
from catalog.models import EditorialRevision, TheoryTimelineEvent, Work
from common.capabilities import Capability, has_capability, capability_snapshot
from distribution import intelligent_budget as budget
from . import intelligent_materials as materials, intelligent_references as references
from .intelligent_frame import Frame, check_facts, LABELS
from .intelligent_harness import LOCAL_ONLY, WRITE
from .intelligent_review import Changed, model
from .intelligent_sources import public_line, UNSAFE
from .scoped_search import public_scholar_queryset


GOALS = {
    "bio": "简述这位学者的生平与研究，不推断师承或评价。",
    "history": "按资料中的时间先后简述发展，不推断起源或因果。",
    "definition": "说明这个概念的含义和适用范围，不扩大原意。",
    "overview": "结合已有资料写一句简介，不推断学术立场。",
}
PROMPTS = (
    ("page", r"我在哪|我现在在哪|我到了|哪个页面|哪个栏目|当前页|我填|刚填|刚写|改了|还缺|没填|漏了|下一步|接下来|怎么做|怎么填|这页|检查表单"),
    ("relations", r"关系|继承|师承|影响了|谁影响|回应|争论|批评"),
    ("works", r"著作|作品|哪些书|代表作|写过|读什么"),
    ("dates", r"生卒|生年|卒年|哪年生|出生|去世|逝世|哪年死|生于|卒于|活了多久"),
    ("bio", r"生平|传记|经历|何许人|是谁|谁是|个人简介|人物介绍|事迹"),
    ("history", r"发展|脉络|沿革|演变|起源|源流|的历史|阶段|形成|年表"),
    ("definition", r"什么是|定义|内涵|含义|指什么|适用|概念|是什么"),
)
SUBJECT = r"学者|人物|作者|流派|学派|理论|主题|概念|作品|书|它|他|她|条目|人"
ALLOWED = {"scholar", "node", "topic", "discipline", "subdiscipline", "work", "reading_path", "issue"}
PAGE_NAMES = {**materials.NAMES, "publication":"发布检查", "file":"文件", "work":"书目", "bibliography":"出版信息",
              "contributors":"贡献者", "classification":"分类", "knowledge":"关联知识", "curation":"策划",
              "person":"人物", "media":"配图", "timeline":"时间线", "intake":"收件", "outline":"目录", "ocr":"文字识别"}


class AcademicSearch(serializers.Serializer):
    term = serializers.CharField(min_length=2, max_length=48)
    automatic = serializers.BooleanField(default=False)
    providers = serializers.ListField(child=serializers.ChoiceField(choices=["crossref","openalex"]), min_length=1, max_length=2)

    def to_internal_value(self, data):
        if not isinstance(data,dict) or set(data)-{"term","providers","automatic"}:
            raise ValidationError("请只选择资料库和公开检索词。")
        return super().to_internal_value(data)


class Question(serializers.Serializer):
    action = serializers.ChoiceField(choices=["answer"])
    question = serializers.CharField(max_length=240)
    section = serializers.RegexField(r"^[a-z_]{1,40}$")
    form_name = serializers.CharField(max_length=80, required=False)
    object = materials.Reference(required=False)
    frame = Frame(required=False)
    # A continuation refers to a subject, never to a previous generated answer.
    follow = materials.Reference(required=False)
    previous = materials.Reference(required=False)
    pair = materials.Reference(many=True, max_length=2, required=False)
    selected = materials.Reference(many=True, min_length=2, max_length=2, required=False)
    focus = serializers.ChoiceField(choices=["compare","lineage","verify","method","scope","counter"], required=False)
    explore = serializers.BooleanField(default=False)
    full = serializers.BooleanField(default=False)
    guided = serializers.BooleanField(default=False)
    reset_plan = serializers.BooleanField(default=False)
    objective = serializers.CharField(max_length=120, required=False)
    checkpoint = serializers.UUIDField(required=False)
    activity = serializers.ListField(child=serializers.ChoiceField(choices=[
        "compare","verify","counter","search","answer","insert","undo","online",
    ]), max_length=4, required=False)
    research = AcademicSearch(required=False)
    source_token = serializers.RegexField(r"^[a-f0-9]{48}$",required=False)
    papers = serializers.ListField(child=serializers.RegexField(r"^[a-f0-9]{20}$"),max_length=12,required=False)
    library = serializers.BooleanField(required=False)
    prior = serializers.RegexField(r"^[a-f0-9]{64}$",required=False)
    review_answer = serializers.BooleanField(default=False)
    keep_local = serializers.BooleanField(default=False)
    fingerprint = serializers.RegexField(r"^[a-f0-9]{64}$", required=False)
    cloud = serializers.BooleanField(default=False)
    online = serializers.BooleanField(default=False)

    def validate(self, d):
        if set(self.initial_data) - set(self.fields):
            raise ValidationError("问答只读取本页和所选对象。")
        if ("selected" in d or d.get("pair") or d.get("focus") or d.get("previous")) and not d["explore"]:
            raise ValidationError("请重新打开问答。")
        if d.get("frame") and d["frame"]["section"] != d["section"]:
            raise ValidationError("页面已切换，请重新提问。")
        if d.get("form_name") and (d["section"] not in {"scholar", "node"} or not d.get("frame")):
            raise ValidationError("请核对名称所在的表单。")
        obj = d.get("object")
        if obj and d["section"] in ALLOWED and obj["kind"] != d["section"]:
            raise ValidationError("请先核对本页对象。")
        if d.get("prior") and not d["full"]:
            raise ValidationError("请重新提问。")
        if d["full"] and not d["explore"]:
            raise ValidationError("请重新打开随页问答。")
        if d["review_answer"] and (not d["full"] or not d.get("fingerprint") or d["online"] or d["cloud"]):
            raise ValidationError("请在当前回答中核对选段。")
        external={"research","source_token","papers","library"}
        if (d["reset_plan"] and not d["guided"]) or (d["guided"] and not d["full"]) or (not d["guided"] and
                (external|{"checkpoint","activity","objective"}).intersection(d)):
            raise ValidationError("请从随页问答中确认本次任务。")
        if d.get("research") and (not d.get("fingerprint") or d["cloud"] or d["review_answer"]
                                  or d["online"] or d.get("source_token")):
            raise ValidationError("先确认检索词，查看结果后再决定是否发送。")
        if ("papers" in d or "library" in d) and not d.get("source_token"):
            raise ValidationError("请先查看本次检索结果。")
        if d.get("source_token") and (d["online"] or "papers" not in d or "library" not in d):
            raise ValidationError("请核对已选资料。")
        if d["cloud"] or d["online"]:
            if not d.get("fingerprint") or d["cloud"] == d["online"]:
                raise ValidationError("请先查看本次要核对的资料。")
        return d


TABS = {"identity":"基本信息", "biography":"生平", "timeline":"时间线", "works":"著作",
        "relations":"关系", "passages":"原文", "concepts":"概念", "publication":"发布", "media":"配图",
        "preview":"预览", "sources":"资料来源", "network":"学术关系", "paths":"阅读路径",
        "questions":"问题", "history":"历程", "methods":"方法", "versions":"版本", "manual":"手工编目"}


def intent(question):
    if re.search(r"我(?:刚刚?|刚才|已经|之前|现在)?(?:填|写过|改了|刚写)|刚(?:刚|才)?(?:填|写)|没填|还缺|怎么填", question):
        return "page"
    if (re.search("生平|传记|简介|经历", question) and re.search("生卒|出生|去世", question)
            or re.search("学术经历|(?:他|她|学者)(?:的)?一生", question)):
        return "bio"
    return next((key for key, pattern in PROMPTS if re.search(pattern, question)), "overview")


def subject(question):
    quoted = re.findall(r"[《“「]([^》”」]{2,60})[》”」]", question)
    if quoted:
        return quoted[0]
    # Keep a named subject distinct from a pronoun. Never turn an unrecognised name into a page match.
    q = re.sub(r"^(?:(?:麻烦(?:你|您)?|(?:你|您)(?=能|会|知道|觉得|可以|帮|是否)|我想(?:知道|了解)|知道|能否|是否|会不会|只在馆内|只查馆内|不用联网|不要联网|仅用馆内|请问|请|帮我|替我|给我|可以|能不能|能|简单|简要|具体|详细(?:地)?|展开(?:讲讲|说说)?|继续|接着|为我|介绍一下|介绍下|讲讲|说说|说一下|说一说|谈谈|介绍|简述|概述|梳理|查查|查一下|告诉我|写(?:一下|一(?:小段|段|篇|个|份)|个)?|查|核对一下|核对|那么|那|再|也|一下|关于|概括|解释一下|解释|什么是|谁是|学者)\s*)+", "", question)
    q = re.sub(r"[呀啊呢吗？?。！!\s]+$", "", q.strip())
    q = re.sub(r"^(?:简要|简单|具体|一下|一段|一句|一个|的|有关|一下子|为我)", "", q)
    q = re.sub(r"^(.+?)是(?:在)?(?:哪一年|哪年|何时|什么时候)", r"\1何时", q)
    q = re.split(r"(?:的)?(?:生平|生卒|生年|卒年|传记|简介|个人简介|学术经历|经历|介绍|是[谁什么]|何时|几几年|哪[一]?年|什么时候|生于|卒于|出生|逝世|去世|(?:有|分为|经历了)?哪?几(?:个|大)?(?:发展)?阶段|有哪?几个(?=发展)|发展|有哪些阶段|年表|历史脉络|历史沿革|脉络|沿革|演变|起源|源流|如何|怎么|代表作|作品|著作|有哪些|(?:写|出版|发表)(?:过|了)|哪些书|定义|含义|内涵|观点|适用范围|主要|研究方向|核心|指什么|有什么|学术贡献|学术关系|师承|关系|影响了|研究什么|历史$|和谁|是不是)", q)[0]
    q = re.sub(r"(?:的|是|在|于|还|有|又|从何|分别|大概|到底|具体|何|都|、|，|,|\s)+$", "", q)
    if re.fullmatch(r"(?:他|她|这位学者|这个人)(?:的)?(?:一生|这一生|一生中|生前|一辈子)",q):
        return ""
    if re.fullmatch(r"(?:导读|导语|内容提要|提要|简介|一段简介|理论边界|哪些事件足以划分|怎样判断哪些事件足以划分)",q):
        return ""
    if q in ("先说说","这位的","一个人的","该人物","那他","那她","代表","再说说","现在","他还","她还"):
        return ""
    if re.fullmatch(r"(?:当前|当前这位|当前这个|这个|这位|该|这一个|这里的|这本|这个理论|本页的|本页|这|那个|那位|这名|此|本|这条|当前的|当前页的|这一|这种|这门|它的|他的|她的|其|一位|一个|怎么|如何)?(?:理论流派|" + SUBJECT + r")?", q):
        return ""
    return q.strip()


def target(data, aim):
    # A reference to the open record takes precedence over an earlier conversational subject.
    if aim == "page" or re.search("本页|当前|这条记录|正在编辑|页面上|回到", data["question"]):
        return data.get("object")
    return data.get("follow") or data.get("object")


def resolve(data, actor, kind):
    name = "" if kind == "page" else subject(data["question"])
    ref = target(data, kind)
    inferred = not ref and not name and kind != "page" and bool(data.get("form_name"))
    if inferred:
        name = data["form_name"]
    if ref:
        obj = materials.queryset(ref["kind"], actor).filter(pk=ref["id"]).first()
        if not obj:
            raise Changed()
        if ref.get("edition_id") and not obj.editions.filter(pk=ref["edition_id"]).exists():
            raise Changed()
        label = materials.card(ref["kind"], obj)["label"]
        if not name or references._key(name) == references._key(label):
            return ref["kind"], obj, [], ""
    if not name:
        return "", None, [], ""
    if len(name) > 60:
        return "", None, [], ""
    return named(name,actor,data["section"] if inferred else None)


def named(name, actor, restrict=None):
    # Exact names and approved variants only. Ambiguity must be resolved by the editor.
    choices = []
    for t in ("scholar", "node", "topic", "work", "discipline", "subdiscipline"):
        if restrict and t != restrict:
            continue
        filters = Q(**{materials.FIELDS[t]+"__iexact":name})
        if t == "scholar":
            filters |= Q(person__original_name__iexact=name) | Q(
                person__name_variants__name__iexact=name, person__name_variants__is_verified=True,
                person__name_variants__displayable=True)
        if t == "node":
            filters |= Q(canonical_name_en__iexact=name) | Q(aliases__alias__iexact=name, aliases__is_verified=True)
        for item in materials.queryset(t, actor).filter(filters).distinct().order_by("pk")[:3]:
            choices.append((t, item))
    if len(choices) == 1:
        return *choices[0], [], ""
    return "", None, [materials.card(k,r) for k,r in choices[:6]], name


def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def sources(kind, obj, aim, edition_id=None):
    card = materials.card(kind, obj)
    name = card["label"]
    result = []
    is_public = False

    def add(title, text, url="", public=False):
        text = clean(text)
        if not text:
            return
        if public and (UNSAFE.search(text) or ai.SENSITIVE.search(text) or references.PRIVATE.search(text)
                       or LOCAL_ONLY.search(text) or WRITE.search(text)):
            public = False
        if len(text)>210:
            text = text[:209]+"…"
        item = dict(title=title, text=text, url=url or card["url"], share=public)
        if not any(r["text"] == text for r in result):
            result.append(item)

    if kind=="scholar":
        p = obj.person
        is_public = public_scholar_queryset().filter(pk=obj.pk).exists()
        snap = EditorialRevision.objects.filter(target_type="scholar_profile", target_id=obj.pk, status="published"
            ).order_by("-revision").values_list("materialized_preview", flat=True).first() or {}
        profile = snap.get("person") or {}
        shared = is_public and profile.get("preferred_name")==name
        birth, death = p.birth_year, p.death_year
        if birth and death and birth > death:
            add("年代疑点","馆内登记的出生年晚于逝世年，请核对人物档案。")
        elif birth or death:
            dates = "，".join(x for x in [f"{birth} 年出生" if birth else "出生年待核",
                                      f"{death} 年去世" if death else "未登记逝世年"] if x)
            add("人物档案",name+dates+"。", public=shared and
                (birth,death)==(profile.get("birth_year"),profile.get("death_year")))
        for title, value, published in (("学者简介",obj.short_description,snap.get("short_description")),
                                        ("人物生平",p.biography,profile.get("biography"))):
            add(title,value,public=shared and bool(value) and value==published)
        for entry in (obj.timeline or [])[:4]:
            if isinstance(entry,dict):
                add("人物年表"," ".join(clean(entry.get(k)) for k in ("year","date","title","event") if entry.get(k)))
    elif kind=="node":
        snap = EditorialRevision.objects.filter(target_type="knowledge_node", target_id=obj.pk,
            status="published").order_by("-revision").values_list("materialized_preview", flat=True).first()
        is_public = obj.status=="published" and (snap is None or snap.get("canonical_name_zh")==name)
        def shared(key):
            return is_public and (snap is None or snap.get(key)==getattr(obj,key))
        when = obj.period_label or (f"{obj.start_year} 年起" if obj.start_year else "")
        add("条目所列时期",when)
        add("流派简介",obj.summary,public=shared("summary"))
        add("定义",obj.definition,public=shared("definition"))
        add("适用范围",obj.theoretical_boundary,public=shared("theoretical_boundary"))
    elif kind=="work":
        ed = obj.editions.order_by("-is_primary","pk")
        if edition_id:
            ed=ed.filter(pk=edition_id)
        for edition in ed[:4]:
            add("馆藏版本"," · ".join(str(t) for t in (name,edition.version_label,edition.publisher,
                edition.publication_year) if t),card["url"]+"?edition="+str(edition.pk))
    elif kind not in ("issue",):
        for field in ("description","problem_statement","introduction","learning_goal","research_object"):
            add("条目说明",getattr(obj,field,""))
    if kind in ("node","scholar") and aim in ("history","bio","overview"):
        match = Q(normalized_relations__node=obj) if kind=="node" else Q(scholar=obj)|Q(normalized_relations__scholar=obj)
        events = TheoryTimelineEvent.objects.filter(match,review_status="approved",merged_into__isnull=True)
        for event in events.distinct().order_by("start_year","pk")[:5]:
            when = event.date_label or str(event.start_year or "")
            if when:
                add("馆内年表",when+" · "+event.title, f"/admin/theories/timeline?event={event.pk}", public=is_public)
    if aim=="relations" and kind in ("scholar","node"):
        for link in materials.connections({kind:{obj.pk:obj}})[:5]:
            symbol = " → " if link["direction"]=="directed" else " 与 "
            add("馆内关系",link["left"]["label"]+symbol+link["right"]["label"]+" · "+link["relation"])
    if aim in ("works","bio","overview","history"):
        works=materials.related(kind,obj) if kind not in ("issue","work") else []
        for work in Work.objects.filter(pk__in=works).order_by("pk")[:4]:
            add("关联作品",work.title,materials.card("work",work)["url"])
    return card,result,is_public


def render(card, facts, aim, frame):
    name=card["label"]
    def take(*titles):
        return [r["text"] for r in facts if r["title"] in titles]
    if aim=="dates":
        if card["kind"]!="scholar":
            return "当前对象不是人物档案。请写出学者全名，再核对生卒年。"
        dates=take("人物档案","年代疑点")
        return dates[0] if dates else f"馆内还没有可核对的{name}生卒年。请对照人物档案或查公开资料。"
    if aim=="works":
        works=take("关联作品")
        return (name+"的馆内关联作品有"+"、".join(f"《{w}》" for w in works)+"。具体分工请看各版署名。"
                if works else f"还没查到{name}的关联作品。请检查署名和其他译名。")
    if aim=="relations":
        links=take("馆内关系")
        return ("现有记录中，"+"。".join(links[:3])+"。请回到双方原文核对方向。" if links else
                "还没有匹配的关系记录。请补充双方原文或直接引证，不能仅凭主题接近推断继承。")
    if aim=="bio" and card["kind"]!="scholar":
        return "请写出学者全名，或先打开学者档案，再核对生平。"
    if aim=="bio" and not take("学者简介","人物生平","人物年表"):
        return " ".join(take("人物档案","年代疑点")+["还没有可核对的生平简介。请先找一条人物资料，避免按署名推断经历。"])
    if aim=="definition":
        lines=take("定义","适用范围") or take("流派简介","条目说明")
    elif aim=="history":
        lines=take("条目所列时期","馆内年表","人物年表")
        if len(take("馆内年表","人物年表"))<2:
            return " ".join(lines+take("流派简介","定义","条目说明")[:1]+["现有材料不足以划分发展阶段。请补充带年代和来源的事件。"])
        return "按馆内年表可先核对这些节点。"+"。".join(lines[:5])+"。时间先后不能证明思想继承。"
    else:
        lines=take("人物档案","年代疑点","学者简介","人物生平","人物年表","流派简介","定义","馆藏版本","条目说明")
    if lines:
        return " ".join(lines[:3])
    if frame and frame["facts"]:
        return "当前表单中有"+str(len(frame["facts"]))+"项信息可核对。还缺独立来源，请先核对原文或人物档案。"
    return f"馆内还没有足够材料介绍{name}。请先核对名称、年代和来源。"


def wire(card, facts, aim):
    """Never send arbitrary prompts, aliases, snippets, dates from the form or unpublished biographies."""
    if aim=="bio" and not any(f["title"] in ("学者简介","人物生平") and f["share"] for f in facts):
        return []
    if aim not in GOALS or (aim=="history" and sum(r["title"]=="馆内年表" for r in facts)<2):
        return []
    if aim=="history":
        facts=[r for r in facts if r["title"]=="馆内年表"][:3]
    lines=[]
    for role, title, text in [("description","对象",card["label"])]+[
        ("description",r["title"],r["text"]) for r in facts if r["share"]
    ][:4]+[("goal","任务",GOALS[aim])]:
        if title in {"学者简介","人物生平","定义","流派简介","适用范围"} and len(title+"｜"+text)>90:
            # Only complete sentences. The full string was screened before truncating its local preview.
            prefix = text[:89-len(title)]
            text = prefix[:prefix.rfind("。")+1]
            if not text:
                continue
        value=title+"｜"+text
        if (not public_line(value) or references.PRIVATE.search(value) or LOCAL_ONLY.search(value)
                or WRITE.search(value) or text.endswith("…")):
            continue
        entry=dict(role=role,title=title,text=text,value=value)
        if aim=="history" and title=="馆内年表":
            entry["answer_event"]=True
        lines.append(entry)
    if len(lines)<(4 if aim=="history" else 3) or lines[0]["title"]!="对象" or lines[-1]["role"]!="goal":
        return []
    if aim=="bio" and not any(r["title"] in ("人物生平","学者简介") for r in lines):
        return []
    return lines


def form_warning(data, kind, obj):
    frame = data.get("frame") or {}
    if not frame.get("dirty") or not obj or data["section"] != kind:
        return ""
    active = data.get("object")
    if active and active["id"] != obj.pk:
        return ""
    name = data.get("form_name")
    if not active and (not name or subject(data["question"])):
        return ""
    if name and references._key(name) != references._key(materials.card(kind, obj)["label"]):
        return f"表单填写的是“{name}”，和馆内名称不同。请先确认是否为同一条记录。"
    if kind != "scholar":
        return ""
    years = next((r["value"] for r in frame["facts"] if r["field"] == "dates"), "")
    for role, label, saved in (("生于","出生年",obj.person.birth_year), ("卒于","逝世年",obj.person.death_year)):
        change = re.search(role + r"\s*(\d{4})(?!\d)", years)
        if change and str(saved or "") != change[1]:
            before = f"馆内记为 {saved} 年" if saved else "馆内尚未登记"
            return f"{label}在表单中是 {change[1]} 年，{before}。请先核对出处。"
    return ""


def local(data, actor):
    q = data["question"]
    aim = intent(q)
    if data.get("explore") and not WRITE.search(q):
        from .intelligent_dialog import discuss, previous_context
        data = previous_context(data)
        q = data["question"]
        aim = intent(q)
        if aim != "page":
            response = discuss(data,actor,aim)
            if response is not None:
                return response
    kind, obj, matches, name = resolve(data,actor,aim)
    frame = data.get("frame")
    warning = check_facts(data) or form_warning(data,kind,obj)
    inferred = not target(data,aim) and data.get("form_name") and not subject(q) and aim != "page"
    blocked = bool(inferred or data.get("keep_local") or LOCAL_ONLY.search(q) or WRITE.search(q) or warning or any(
        LOCAL_ONLY.search(f["value"]) or WRITE.search(f["value"]) for f in (frame or {}).get("facts",[])
    ))
    ref = target(data,aim) or {}
    edition_id = ref.get("edition_id") if obj and ref.get("id")==obj.pk else None
    card, facts, is_public = sources(kind,obj,aim,edition_id) if obj else (None,[],False)
    if card and kind=="scholar" and aim=="overview" and "简介" in q:
        aim="bio"
    if card and edition_id:
        card["edition_id"]=str(edition_id)
    lines=[]
    if WRITE.search(q):
        text = "这里只提供核对建议。请到原编辑器查看差异，再按权限操作。"
    elif aim=="page":
        fields = (frame or {}).get("facts",[])
        changes = "、".join(LABELS[r["field"]] for r in fields)
        if re.search(r"刚(?:刚|才)?(?:填|写)|我(?:已经|之前|现在)?(?:填|改)", q):
            changes = "、".join(LABELS[r["field"]]+"“"+r["value"]+("…" if r["partial"] else "")+"”" for r in fields)
        tab = TABS.get((frame or {}).get("tab"))
        text = "你正在查看"+PAGE_NAMES.get(data["section"],"后台")+("的“"+tab+"”栏" if tab else "")+"。"
        if data.get("form_name") and not card:
            text += "表单名称是“"+data["form_name"]+"”，尚未绑定馆内记录。"
        if card:
            text += "当前对象是“"+card["label"]+"”。"
        if changes:
            text += ("表单有未保存内容，已带入" if frame["dirty"] else "已带入")+changes+"。"
        if frame and frame["dirty"] and not changes:
            text += "表单有未保存内容，本栏没有可带入的字段。"
        if frame and frame["total"]:
            text += f"当前已选 {frame['total']} 项。"
        text += warning or {"scholar":"先核对姓名和生卒年，再给生平补出处。","node":"先核对定义，再查时间线及其文献依据。",
                 "issue":"先核对导语和引文归属，再安排选材。","publication":"请查看发布检查里的阻断项。",
                 "reading_path":"核对当前问题和每一步选材是否一致。"}.get(data["section"],"先核对当前记录的来源和版本。")
    elif matches:
        text = "这个名称对应多条馆内记录。请先打开要核对的那一条。"
    elif not obj:
        text = "没有找到与“"+name+"”完全匹配的条目。请核对全名或其他译名。" if name else "请告诉我学者全名或流派名称，也可以打开对应条目再问。"
    else:
        text = render(card,facts,aim, frame if not name else None)
        if warning and (ref.get("id")==obj.pk or inferred):
            text = warning+" 馆内资料如下。"+text
        if inferred:
            text = "按表单名称找到了同名记录，请核对身份。"+text
        if not blocked and is_public and not any(f["title"]=="年代疑点" for f in facts):
            lines = wire(card,facts,aim)
    if aim=="page" or WRITE.search(q):
        facts=[]
    lookup_kind="person" if kind=="scholar" or aim in {"dates","bio"} else ("book" if kind=="work" else "subject")
    term = references.clean_query(lookup_kind,card["label"] if card else name) if not blocked and not matches and aim!="page" else ""
    if aim in {"bio","dates"} and kind and kind!="scholar":
        term=""
    if obj and not is_public and kind not in ("scholar","node","topic","work"):
        term=""
    # A draft's title may only be looked up when the editor explicitly typed it.
    if obj and not is_public and term and term not in q:
        term=""
    digest=hashlib.sha256(json.dumps([str(actor.pk),getattr(obj,"updated_at",None),
        getattr(getattr(obj,"person",None),"updated_at",None),data["section"],data.get("object"),data.get("follow"),
        q,data.get("form_name"),card,facts,frame,lines,term,data.get("previous"),data.get("explore")],default=str,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {"answer":text, "subject":card, "matches":matches, "facts":facts, "term":term, "intent":aim,
            "auto_lookup":bool(term and is_public and any(r["share"] for r in facts) and (aim in {"dates","bio","history","definition"} and (
                not facts or re.search("未登记|待核|没有可核对|不足|还没有",text) or re.search("联网|补证|查证",q)))) ,
            "fingerprint":digest,"public_lines":[r["value"] for r in lines]},lines,lookup_kind


def supports_summary(text, cited, aim):
    """Reject unbound numerals, reversed dates and claims that introduce a new relationship."""
    if not cited:
        return False
    source = " ".join(row["text"] for row in cited)
    if not set(re.findall(r"\d+",text)) <= set(re.findall(r"\d+",source)):
        return False
    for claim in ("继承","师承","创立","首创","奠基","导致","影响了","首次","批判","批评了","反对"):
        if claim in text and claim not in source:
            return False
    if aim=="bio":
        for birth,death in re.findall(r"(\d{4})\s*年?\s*[-—–~至]\s*(\d{4})",text):
            if not re.search(birth+r"\s*年出生",source) or not re.search(death+r"\s*年去世",source):
                return False
        if not any(r["title"] in ("学者简介","人物生平") for r in cited):
            return False
        for year,tag in re.findall(r"(\d{4})\s*年?\s*(出生|生于|去世|逝世|卒于|卒|生)",text):
            role = "出生" if tag in ("出生","生于","生") else "去世"
            if not re.search(year+r"\s*年"+role,source):
                return False
        for tag,year in re.findall(r"(生于|出生于|卒于|逝世于|去世于)\s*(\d{4})",text):
            if not re.search(year+r"\s*年"+("出生" if "生" in tag else "去世"),source):
                return False
    return True


def answer(request, actor):
    form = Question(data=request)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    from .intelligent_capture import accepted
    accepted(actor, data)
    out,lines,kind = local(data, actor)
    notes=out.pop("search_notes",[])
    if data["full"]:
        from .intelligent_long_answer import attach
        attach(data,actor,out,notes)
    elif data.get("fingerprint") and data["fingerprint"]!=out["fingerprint"]:
        raise Changed()
    if data["online"] and data.get("guided") and out["assignment"]["required"]:
        raise PermissionDenied("请按本题要求选择学术库。")
    if data["online"]:
        if not out["term"]:
            raise PermissionDenied("没有可公开查询的名称。")
        results = references.lookup(kind,out["term"],actor)
        out["links"]=list(results["links"])
        out["manual_links"]=list(results["manual_links"])
        notes.extend(results["notes"])
        for term in out.get("extra_terms",[]):
            extra=references.lookup(kind,term,actor)
            seen={r["url"] for r in out["links"]}
            out["links"].extend(r for r in extra["links"] if r["url"] not in seen)
            out["manual_links"]=[{**r,"label":r["label"]+" · "+out["term"]} for r in out["manual_links"]]
            out["manual_links"].extend({**r,"label":r["label"]+" · "+term} for r in extra["manual_links"])
            notes.extend(n for n in extra["notes"] if n not in notes)
        if kind=="person" and len(results["links"])==1:
            item=results["links"][0]
            if item.get("identity") and not item.get("partial"):
                from .intelligent_dialog import correction
                out["reference"]=correction(out,item)
        elif out["links"]:
            notes.append("检索结果供查找出处，尚未核对原文。")
    if data["cloud"] and not data["full"]:
        if not lines:
            raise PermissionDenied("当前材料不能发送给模型。")
        # The cache belongs to the validated public payload. A different phrasing or local draft
        # must not spend a second reservation for the same subject and the same summary.
        request_hash=hashlib.sha256(ai.pack(["page-answer-v2",(out.get("subject") or {}).get("id"),lines])).hexdigest()
        result, _ = model("prose",[{**r, "dialog":True} for r in lines],actor,request_hash,notes,False)
        if result.get("text"):
            ids=[i for i in result["rows"] if lines[i-1]["role"]!="goal"]
            # Do not let a task label, a name alone or a mismatched date support an answer.
            from .intelligent_dialog import supports_discussion
            cited=[lines[i-1] for i in ids]
            valid=(supports_discussion(result,cited,lines) if out.get("discussion") else any(i>1 for i in ids))
            if valid and supports_summary(result["text"],cited,out["intent"]):
                out["draft"]=result["text"]
                out["citations"]=[lines[i-1]["value"] for i in ids]
        if not out.get("draft"):
            notes.append("没有得到依据充分的短稿，保留馆内答复。")
    if data["online"] or data["cloud"] or data["review_answer"] or data.get("research") or data.get("source_token"):
        user=type(actor).objects.filter(pk=actor.pk,is_active=True,token_version=actor.token_version).first()
        if (not user or capability_snapshot(user).access_level not in ("admin","superadmin")
                or not all(has_capability(user,k) for k in (Capability.EDIT_METADATA,Capability.RUN_ENRICHMENT))):
            raise PermissionDenied()
        updated=local(data,user)[0]
        if data["full"]:
            check={**data,"cloud":False,"review_answer":False}
            if data.get("research"):
                check.pop("research")
                check.pop("fingerprint",None)
                check.update(source_token=out["study"]["token"],papers=out["study"]["selected"],library=out["study"]["library"])
            attach(check,user,updated,[])
        if updated["fingerprint"]!=out["fingerprint"]:
            raise Changed()
    return {**out,"keep_local":bool(data["keep_local"] or LOCAL_ONLY.search(data["question"])),"notes":notes,"configured":ai.configured(),"quota":budget.status(str(actor.pk), "study" if out.get("study") else "answer" if data["full"] else "dialog")}

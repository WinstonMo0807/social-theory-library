"""Ground independent research questions in raw text. Never cite the role classifier."""
from ..academic_reading import digest, ensure
from . import chapter_revisit as rv, discourse_notes as dn
from . import scholarly_context as ctx

au = dn.units
PROMPT = dn.SYSTEM + """
前后文仅帮助阅读，不可引用。若选项不足，选择待补读。适用范围写明材料中的分析单位和成立条件。
优先核查问题如何提出、概念辨析、研究方法与限定条件。图题或引文不能单独充当作者论点。"""


def request(book, plan, row, i, model):
    _, raw, _, proofs = rv.cr.request(book, plan, row, i, model)
    types = [*au.TYPES, dn.HOLD]
    body = dict(类别=types, 声音=list(au.VOICES), 极性=list(dn.dr.POLARITY),
                前文=raw["前文"], 原句=[[str(n), text] for n,_,text in raw["正文"]], 后文=raw["后文"])
    slots = dict(type="array", maxItems=4, items=au._enum(map(str, proofs)))
    shape = au._object(问题=au._text(85), 释义=au._text(145), 类别=au._enum(types),
                       声音=au._enum(au.VOICES), 极性=au._enum(dn.dr.POLARITY), 适用范围=au._text(85),
                       依据=slots, 限定=slots, 异议=slots, 待查=au._text(80))
    return rv.call(book, model, plan["parts"][i]["proof"], PROMPT, body, shape, 480)


def bind(book, plan, row, i, model, checks, answer):
    req = request(book, plan, row, i, model)
    raw = rv.reply(req, model, answer)
    data, proofs = dn.dr.prepare(book, plan, i)
    ensure([r["ref"] for r in checks] == list(proofs.values()), "stale_context")
    rules = req[3]["properties"]
    ensure(type(raw) is dict and raw.keys() == rules.keys(), "wrong_shape")
    links = []
    for name, rule in rules.items():
        value = raw[name]
        if name in dn.GROUPS:
            ensure(type(value) is list and len(value) <= 4 and
                   all(v in rule["items"]["enum"] for v in value), "unknown_sentence")
            links.extend(dict(i=int(v), role=dn.GROUPS[name]) for v in value)
        else:
            ensure(type(value) is str and (value in rule["enum"] if "enum" in rule
                   else len(value)<=rule["maxLength"]), "wrong_value")
    selection = {v["i"] for v in links}
    part = plan["parts"][i]
    contexts = list(proofs.values())
    for field, step in (("before",-1), ("after",1)):
        if data[field]:
            other = plan["parts"][i+step]
            ref = book.evidence(other["ranges"])
            ensure(ref["id"] == other["proof"], "context_changed")
            contexts.append(ref)
    def hold(reason):
        return dict(status=dn.HOLD, reason=reason, input=req[0], contexts=contexts)
    if len(selection) != len(links) or len(links) > 8:
        return hold("证据作用重复或过多，需逐句辨别")
    if (not raw["依据"] or raw["类别"]==dn.HOLD or
            not all(raw[f].strip() for f in ("问题","释义"))):
        return hold(raw["待查"].strip() or "尚无可独立核引的判断")
    entry = dict(kind=raw["类别"], question=raw["问题"], statement=raw["释义"],
                 voice=raw["声音"], stance=raw["极性"], scope=raw["适用范围"],
                 speaker="", term="", facets=[], evidence=links)
    pending = raw["待查"].strip() or "核对释义、发言者与范围"
    reply = dict(status=dn.HOLD, review=pending, units=[entry])
    unit, = au.bind(book, part, reply, proofs, model, req[0])["units"]
    flags = set(unit["review_flags"]) | {"machine_question", "check_voice_and_scope"}
    followup = []
    for n, check in enumerate(checks,1):
        ref = check["ref"]
        text, = book.verify(ref)
        cues = {list(ctx.RULES)[kind] for kind,_,_ in ctx.signals(text,0)}
        if n in selection:
            if check["conflict"]:
                flags.add("check_function")
            if set(check["roles"]) & {"原文异常","待补读","语境"}:
                flags.add("check_sentence")
        elif (set(check["roles"]) & {"异议","限定"} or cues & {"condition","objection","revision"}):
            flags.add("revisit_omitted_context")
            followup.append(ref)
    if raw["适用范围"].strip() and not raw["限定"]:
        flags.add("scope_without_separate_evidence")
    unit.update(edition=book.source["edition"], group=part["group"], input=req[0], model=model,
                review_flags=sorted(flags), question_source="machine", check=pending,
                approval="unreviewed", publication_eligible=False, retrieval_eligible=False)
    unit["id"] = digest([unit, checks, contexts])
    return dict(status="candidate", unit=unit, contexts=contexts, followup=followup, input=req[0])

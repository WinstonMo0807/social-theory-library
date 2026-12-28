"""Audit the range of a draft against the exact clauses it could cite.

The unaltered scope field, a proposed qualifying excerpt and the wording
of the primary source are three independent observations. No automatic
inference of applicability, authorship, agreement, or lack of a restriction.
"""
from collections import defaultdict
from dataclasses import dataclass
import re

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from ..retrieval import argument_ranges as ar, argument_roles
from . import reading_markers as marks
from .book_review import ROLES
from .reading_alternatives import _Comparison

VERSION = "scope-evidence-2"
KINDS = dict(condition="条件", exception="例外", restriction="范围", unit="分析单位",
             population="研究对象", period="时期", perspective="所论对象")
# Explicit constructions only. A place, a year or a modal alone is not a scope.
CHUNK = r"[^。？！?!，,；;：:\n“”「」]{1,45}?"
RULES = (
    ("unit", re.compile(rf"(?:以|将|將|把){CHUNK}(?:作为|作為|当作|視為|视为|为|為)"
                       r"(?:基本|主要|最小|独立|獨立)?(?:分析|调查|調查|观察|觀察|统计|統計|比较|比較|抽样|抽樣)(?:单位|單位)")),
    ("population", re.compile(rf"(?:以|将|將|把){CHUNK}(?:作为|作為|为|為)(?:主要|具体|具體)?(?:研究|调查|調查|访谈|訪談|观察|觀察|比较|比較)(?:对象|對象)")),
    ("period", re.compile(r"(?:从|從|自)?(?:1[0-9]{3}|20[0-9]{2})年?(?:至|到|—|–|-)(?:1[0-9]{3}|20[0-9]{2})年(?:间|間|期间|期間)?")),
    ("perspective", re.compile(rf"(?:仅就|僅就|就|对|對){CHUNK}(?:而言|来说|來說)")),
    ("condition", re.compile(rf"(?:在|只有在|僅在|仅在){CHUNK}(?:前提|条件|條件|情况|情況|情形)下")),
    ("condition", re.compile(r"(?:如果|若是|假如|倘若)[^，,。；;？!?！\n]{2,76}(?=[，,])|"
                             r"\b(?:if|provided that|on condition that)\s+[^,;.!?\n]{2,100}(?=,)",re.I)),
)
LABEL = dict(empty="原稿未写范围", multiple="正文有多处相同或空白相近的写法",
             absent="可选正文内未逐字找到", layout="排版空白有差异，未作原话",
             elsewhere="原话只在该稿选段之外", partial="原话只与该稿选段部分重合",
             selected="原话完整落在该稿选段内")
TAGS = {"#范围空白":"blank", "#写有范围":"written", "#选段原话":"literal",
        "#范围待核":"check", "#限定引据":"qualifies", "#同句另有":"outside",
        "#释义原话":"in_statement", "#选段有线索":"inside", "#字段写满":"full", "#标为未明或无":"unclear", "#全部范围":"all"}


def wording(text):
    """Return literal hints, not an assertion that a limit applies to this draft."""
    spans = {}
    for d in ar.parse(text):
        if d["kind"] not in KINDS:
            continue
        fields = d["fields"]
        if "left" in fields:
            a = fields["mark"][0]
            b = fields["link" if d["kind"]=="exception" else "left"][1]
        else:
            a,b = fields["extent"]
        spans[a,b] = (d["kind"], bool(d["issues"]))
    for kind,rule in RULES:
        for m in rule.finditer(text):
            a,b = m.span()
            spans.setdefault((a,b),(kind,bool(ar.NEGATED.search(text[max(0,a-16):a]))))
    for (a,b),(kind,warning) in sorted(spans.items()):
        if a<b and text[a:b].strip():
            yield kind,a,b,warning


def coverage(begin, end, cuts):
    """Only adjacent selected characters can jointly cover a source phrase."""
    used = []
    cursor = begin
    for a,b,role in sorted(cuts):
        if a>=end or b<=begin:
            continue
        if a<=cursor:
            cursor = max(cursor,b)
        if role not in used:
            used.append(role)
    if not used:
        return "elsewhere", []
    return ("selected" if cursor>=end else "partial"), used


def locate(book, parents, scope, cuts):
    """Search within a single citable sentence, never in adjacent model context."""
    if not scope.strip():
        return "empty",None,[]
    state, proof = marks.origin.locate(book, scope, parents)
    if state!="unique":
        return state,None,[]
    if "".join(book.verify(proof)) != scope:
        return "layout",None,[]
    parent, = [p for p in parents if marks.overlaps(p,proof)]
    a,b = argument_roles.interval(book,parent,proof)
    state,roles = coverage(a,b,cuts.get(parent["id"],()))
    return state,proof,roles


FIELDS = ("对象","分析单位","时间","地点","条件")
PREFIX = re.compile(r"\s*("+"|".join(FIELDS)+r")\s*[：:]")
MISSING = {"未明","无","没有","未知","未提及","不详","不明","未明确","不明确","不适用","未说明","未给出"}
LABEL.update(structured="分项核对",unknown="原稿标为未明或无，须回读",
             unfinished="未写值或末尾未写完",unparsed="未识别的字段，按原样保留")


def facets(book,parents,value,cuts):
    """Parse only explicit output labels. Do not invent absent fields or complete clipped answers."""
    parts = list(re.finditer(r"[^；;]+",value))
    if not any(PREFIX.match(m[0]) for m in parts):
        return
    for part in parts:
        label = PREFIX.match(part[0])
        a = part.start()+(label.end() if label else 0)
        b = part.end()
        while a<b and value[a].isspace():
            a+=1
        while b>a and value[b-1].isspace():
            b-=1
        raw = value[a:b]
        status, ref, roles = "unparsed",None,[]
        if label:
            if not raw:
                status = "unfinished"
            elif raw in MISSING:
                status = "unknown"
            elif "：" not in raw and not re.search(r"(?:对象|分析单位|时间|地点|条件):",raw):
                status,ref,roles = locate(book,parents,raw,cuts)
        yield dict(field=label[1] if label else "",start=a,stop=b,where=status,roles=roles,
                   id=ref["id"] if ref else ""),ref


def inspect(view, record, check):
    """Build independent findings on visible siblings of the same reply."""
    book = view.book
    _,parents,_ = marks.prepare(book,record)
    common = {book.snapshot,record["id"],*(book.source[k] for k in ("work","edition","rev","revision","asset"))}
    common.update(record["source"][k] for k in ("input","response","initial","initial_response"))
    common.update(record["source"].get(k) for k in ("retry_of",) if record["source"].get(k))
    if book.source.get("scope"):
        common.add(book.source["scope"])
    for ref in record["context"]:
        common.add(ref["id"])
        common.update(s["page_id"] for s in ref["segments"])
    initial = {c["id"]:c["label"] for c in record["coverage"]}
    indexed = {}
    for entry in record["entries"]:
        unit = entry["unit"]
        uid = unit["id"]
        if uid not in view.entries:
            continue
        check()
        ensure(view.entries[uid]==entry and uid in view.packets[record["id"]],"wrong_record")
        refs = {uid,*common}
        cuts = defaultdict(list)
        tags = {"written" if unit["scope"].strip() else "blank"}
        for p in entry["selected"]:
            mid = p["parent"]["id"]
            ensure(mid in initial and p["role"] in ROLES,"outside_record")
            cuts[mid].append((*argument_roles.interval(book,p["parent"],p["ref"]),p["role"]))
            refs.add(p["ref"]["id"])
            if p["role"]=="qualifies":
                tags.add("qualifies")
        value = unit["scope"]
        attributes = list(facets(book,parents,value,cuts))
        if attributes:
            state,proof,roles = "structured",None,[]
        elif value.strip() in MISSING:
            state,proof,roles = "unknown",None,[]
        else:
            state,proof,roles = locate(book,parents,value,cuts)
        statuses = {v["where"] for v,_ in attributes} if attributes else {state}
        if "selected" in statuses:
            tags.add("literal")
        if "unknown" in statuses:
            tags.add("unclear")
        if len(value)==55:
            tags.add("full")
        if statuses-{"selected","empty"} or "full" in tags:
            tags.add("check")
        if proof:
            refs.add(proof["id"])
        refs.update(ref["id"] for _,ref in attributes if ref)
        hits = []
        for mid, intervals in cuts.items():
            if mid not in indexed:
                parent = view.lines[mid]
                text = "".join(book.verify(parent))
                quoted = initial[mid] in ("引述","注释","访谈") or any(c in text for c in '“”「」『』"')
                indexed[mid] = []
                for kind,a,b,risk in wording(text):
                    ref = ar.speech.notes.narrow(book,parent,a,b)
                    ensure("".join(book.verify(ref))==text[a:b],"changed_range")
                    indexed[mid].append((ref,kind,a,b,risk or quoted))
            for ref,kind,a,b,warning in indexed[mid]:
                where, uses = coverage(a,b,intervals)
                tags.add("inside" if where=="selected" else "outside")
                repeated = "".join(book.verify(ref)) in unit["statement"]
                if repeated:
                    tags.add("in_statement")
                hits.append(dict(id=ref["id"],parent=mid,kind=kind,where=where,roles=uses,
                                 repeated=repeated,warning=warning))
                refs.add(ref["id"])
        node = dict(kind="scope_review", version=VERSION, edition=book.source["edition"],
                    target=uid, record=record["id"], group=state, occurrence=proof["id"] if proof else "",
                    roles=roles, tags=sorted(tags), hits=hits, refs=sorted(refs),
                    fields=[part for part,_ in attributes],
                    state="machine_candidate", speaker_verified=False, retrieval_eligible=False,
                    publication_eligible=False, approval="unreviewed")
        pointers = {item[0]["id"]:item[0] for k in cuts for item in indexed[k]}
        if proof:
            pointers[proof["id"]] = proof
        pointers.update({ref["id"]:ref for _,ref in attributes if ref})
        yield dict(node,id=digest(node)),pointers


@dataclass
class Review:
    graph: ResearchLinks
    proofs: dict
    batches: list


def project(view, records, check, *, withdrawn=()):
    """Construct only in a currently authorized volume. Rebuild after permission or source changes."""
    nodes,proofs,by_record = [],{},defaultdict(list)
    seen = set()
    verified = set()
    for record in records:
        check()
        if record["id"] not in view.packets:
            continue
        for node,refs in inspect(view,record,check):
            ensure(node["target"] not in seen, "duplicate_review")
            seen.add(node["target"])
            for k,ref in refs.items():
                ensure(proofs.setdefault(k,ref)==ref,"inconsistent_proof")
            verified.update(node["refs"])
            by_record[record["id"]].append(node["id"])
            nodes.append(node)
    ensure(seen==view.entries.keys(),"lost_review")
    graph = ResearchLinks(nodes,verified,withdrawn=withdrawn)
    visible, keep = [],set()
    for ids in by_record.values():
        group = [graph.nodes[x] for x in ids if x in graph.nodes]
        if group:
            visible.append(group)
            for node in group:
                keep.update(node["refs"])
    return Review(graph,{k:ref for k,ref in proofs.items() if k in keep},visible)


def choose(view, group, query):
    tag,_,phrase = query.partition(" ")
    selector = TAGS.get(tag,"all")
    term = phrase.strip() if tag in TAGS else query
    for node in group:
        if selector!="all" and selector not in node["tags"]:
            continue
        entry = view.entries[node["target"]]
        if not term or any(term in entry["unit"][k] for k in ("scope","statement","question")) or any(
                term in "".join(view.book.verify(p["parent"])) for p in entry["selected"]):
            yield node


def cards(view, audit, query, check):
    for batch in audit.batches:
        check()
        group = list(choose(view,batch,query))
        if not group:
            continue
        members = [n["target"] for n in group]
        source, = _Comparison(view,members).cards("shared","",check)
        evidence = source["evidence"]
        numbers = {r["id"]:i for i,(r,_) in enumerate(evidence,1)}

        def cite(key, label):
            if key not in numbers:
                ref = audit.proofs[key]
                view.book.verify(ref)
                numbers[key] = len(evidence)+1
                evidence.append((ref,f'〔{numbers[key]}〕{label}'))
            return f'〔{numbers[key]}〕'

        def uses(values):
            return "、".join(ROLES[x] for x in values)

        text = ["范围原话只说明字句的位置。请核对限定的是谁的哪一项判断。"]
        for i,node in enumerate(group,1):
            lead = f'稿 {i} · {LABEL[node["group"]]}'
            if node["occurrence"]:
                lead += cite(node["occurrence"],"范围字段原话")
            if node["roles"]:
                lead += "，涉及"+uses(node["roles"])
            if "qualifies" in node["tags"]:
                lead += "。另核原稿标为限定的选段"
            if "full" in node["tags"]:
                lead += "。字段已用满 55 字，请核尾项是否完整"
            text.append(lead)
            value = view.entries[node["target"]]["unit"]["scope"]
            for part in node["fields"]:
                word = value[part["start"]:part["stop"]]
                field = part["field"] or "原稿片段"
                line = f'　{field}「{word}」 · {LABEL[part["where"]]}'
                if part["id"]:
                    line += cite(part["id"],field+"原话")
                if part["roles"]:
                    line += "，涉及"+uses(part["roles"])
                text.append(line)
            for h in node["hits"]:
                state = {"selected":"在选段内", "elsewhere":"在同句其他位置",
                         "partial":"只与选段部分重合"}[h["where"]]
                kind = KINDS[h["kind"]]+"措辞"
                row = f'　{kind}{cite(h["id"],kind)}{state}'
                if h["roles"]:
                    row += "，涉及"+uses(h["roles"])
                if h["repeated"]:
                    row += "，释义有相同字句"
                if h["warning"]:
                    row += "，先核语气、归属和边界"
                text.append(row)
        yield dict(id=digest([VERSION,view.book.snapshot,group[0]["record"],members]),
                   kind=f'范围核引 · {len(group)} 份待查稿',
                   text="\n".join(text)+"\n\n"+source["text"],evidence=evidence)

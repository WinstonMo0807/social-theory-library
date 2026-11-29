"""Optional local-model protocol: select source IDs, never generate offsets.

Every supplied character is retained in ordered, page-bounded source spans.
This makes provenance deterministic; it does not verify claim entailment.
"""
from copy import deepcopy
import re
from rest_framework.exceptions import ValidationError
from catalog.services.knowledge_sources import digest

VERSION = "source_span_ids_v1"
REFERENCE_VERSION = "source_span_ids_v2"
RESOLVER_VERSION = "source_span_ids_exact_duplicate_v1"
CONSTRAINT_VERSION = "source_span_ids_window_enum_v1"


def prepare(data, schema, *, entity_references=False):
    spans = []
    for row in data["ranges"]:
        text = row["text"]
        if row["end"]-row["start"] != len(text):
            raise ValidationError("来源窗口长度不符，未调用模型。")
        boundaries = [m.end() for m in re.finditer(r"[。！？!?]|\.(?=\s|$)|\n\n",text)]
        boundaries.append(len(text))
        left = 0
        for boundary in sorted(set(boundaries)):
            while left < boundary:
                right = min(boundary,left+1000)
                spans.append({"id":f"s{len(spans)+1}","page_number":row["page_number"],
                    "start":row["start"]+left,"end":row["start"]+right,"text":text[left:right]})
                left = right
    packet = {k:v for k,v in data.items() if k != "ranges"}
    if not spans:
        raise ValidationError("来源窗口没有可引用句段，未调用模型。")
    packet.update(evidence_protocol=REFERENCE_VERSION if entity_references else VERSION,
        source_id_constraints=CONSTRAINT_VERSION,source_spans=spans)
    adapted = deepcopy(schema)
    adapted["properties"]["assertions"]["items"]["properties"]["evidence"]["items"] = {
        "type":"object","additionalProperties":False,"required":["span_ids","stance"],"properties":{
            "span_ids":{"type":"array","minItems":1,"maxItems":6,
                "items":{"type":"string","enum":[span["id"] for span in spans]}},
            "stance":schema["properties"]["assertions"]["items"]["properties"]["evidence"]["items"]["properties"]["stance"]}}
    if entity_references:
        entity=adapted['properties']['entities']['items']
        entity['required']=[*entity['required'],'ref']
        entity['properties']['ref']={'type':'string','pattern':'^e[1-9][0-9]*$'}
        assertion=adapted['properties']['assertions']['items']
        reference={'type':'string','pattern':'^(e[1-9][0-9]*)?$'}
        for role in ['claimant','subject','object']:
            assertion['properties'].pop(role)
            assertion['properties'][role+'_ref']=deepcopy(reference)
            assertion['required']=[role+'_ref' if key==role else key for key in assertion['required']]
        participant=assertion['properties']['participants']['items']
        participant['properties'].pop('label')
        participant['properties']['entity_ref']=deepcopy(reference)
        participant['required']=['role','entity_ref']
    return packet,adapted


PROMPT = (
    "按文献次序分析全部 source_spans。每项陈述的 evidence 只填写直接依据的 span_ids 和 stance；"
    "编号只能来自本次输入，不生成字符偏移或自行改写引文。选择具体支持/反对/限定该陈述的句段，"
    "相邻句段必要时联合引用；原文不足则不要提出该陈述。读取范围之外的履历、头衔、年份不得补入。"
    "区分作者、被引述者与被批评者；entities 仅填写原文支持的身份和定义。"
    "claimant、subject、object和participants中的名称必须与本次entities中某个label完全一致；不明确时留空，不能另造身份。"
    "expression填写给定枚举中的论述身份，不填写引文正文。保留条件、方法、限制和相反解释。")

REFERENCE_PROMPT = (
    "按文献次序分析全部source_spans，概括研究问题、方法、论证发展与局限。"
    "entities中的每个身份使用唯一ref（e1、e2等），label保留原文名称，只填写原文支持的身份与定义。"
    "assertions的claimant_ref、subject_ref、object_ref和participants.entity_ref只能指向本次entities中的ref；"
    "原文不明确或不需要实体关系的角色填写空字符串，不为填满关系而创造人物或抽象身份。"
    "区分作者、被引述者和被批评者，不能自动把书籍作者视为全部主张者。"
    "每项evidence选择本次输入的span_ids和stance，不生成偏移或改写引文。"
    "出版信息或序言署名的地点、日期不自动成为主张的适用地区、时间；conditions须有主张本身的依据。"
    "编者转述他人观点时保留转述层级，不能将转述标成direct_quote；claimant_ref与participants的主张者角色须一致。"
    "保留时间、地区、人群和概念条件；区分待检验假说、作者的检验结果与相反解释，"
    "在陈述文字和conditions中保留这种区别，不能单独提取假说而遗漏同一窗口的否定或限制。"
    "原文不足不提出陈述。读取范围之外的履历、头衔、年份不得补入。")

WIKI_REFERENCE_PROMPT = (
    "本批陈述使用a1、a2等短编号；完整检查每一条输入。covered_assertion_ids按输入次序列出本批全部编号，"
    "包括经过检查但未写入新正文的陈述。多个相关陈述可以合成一个patch，其assertion_ids列出实际依据；"
    "不能只为满足覆盖列表而把未引用的陈述加入某段正文的引用。")


def prepare_wiki(data,schema):
    packet,adapted=deepcopy(data),deepcopy(schema)
    references={f'a{i+1}':row['id'] for i,row in enumerate(data['assertions'])}
    for key,row in zip(references,packet['assertions']):row['id']=key
    field={'type':'string','enum':list(references)}
    adapted['properties']['covered_assertion_ids']['items']=deepcopy(field)
    adapted['properties']['patches']['items']['properties']['assertion_ids']['items']=deepcopy(field)
    return packet,adapted,references


def resolve_wiki(output,references):
    result=deepcopy(output)
    def resolve_ids(ids):
        if not isinstance(ids,list) or any(not isinstance(key,str) or key not in references for key in ids):
            raise ValidationError('知识页引用了本批之外的陈述编号。')
        return [references[key] for key in ids]
    result['covered_assertion_ids']=resolve_ids(result.get('covered_assertion_ids'))
    for patch in result.get('patches',[]):
        patch['assertion_ids']=resolve_ids(patch.get('assertion_ids'))
    return result


def resolve(output, packet, *, allow_unresolved=False):
    spans = {s["id"]: s for s in packet["source_spans"]}
    if len(spans) != len(packet["source_spans"]):
        raise ValidationError("输入包中的句段编号并非唯一，无法核对原文。")
    result = deepcopy(output)
    duplicate_ids_removed = 0
    if packet.get('evidence_protocol')==REFERENCE_VERSION:
        identities={};declared={};entities=[];duplicates=[];unresolved=[]
        for entity in result.get('entities',[]):
            key=entity.get('ref')
            if not isinstance(key,str) or not re.fullmatch(r'e[1-9][0-9]*',key):
                raise ValidationError('模型实体编号缺失或重复，未猜测身份关系。')
            if key in declared:
                if entity!=declared[key]:
                    raise ValidationError('模型实体编号重复且内容不同，未猜测身份关系。')
                duplicates.append(key)
                continue
            declared[key]=deepcopy(entity)
            identities[key]=entity['label']
            entity.pop('ref');entities.append(entity)
        result['entities']=entities
        if duplicates:result['exact_duplicate_entity_refs']=duplicates
        def label(key):
            if key=='':return ''
            if not isinstance(key,str) or key not in identities:
                if allow_unresolved:
                    unresolved.append(key)
                    return ''
                raise ValidationError('模型关系引用了未声明的实体编号。')
            return identities[key]
        for statement in result.get('assertions',[]):
            for role in ['claimant','subject','object']:
                reference = statement.pop(role+'_ref',None)
                statement[role]=label(reference)
                if allow_unresolved and reference and reference not in identities:
                    statement.setdefault("unresolved_source_roles",[]).append({"role":role,"source_ref":reference})
            for participant in statement.get('participants',[]):
                reference=participant.pop('entity_ref',None)
                participant['label']=label(reference)
                if allow_unresolved and reference and reference not in identities:
                    participant['unresolved_entity_ref']=reference
        if unresolved:
            result['unresolved_entity_refs']=sorted(set(unresolved))
    for statement in result.get("assertions", []):
        resolved = []
        for evidence in statement.get("evidence", []):
            ids = evidence.get("span_ids")
            if (not isinstance(ids,list) or not 1<=len(ids)<=6
                    or any(not isinstance(key,str) or key not in spans for key in ids)):
                raise ValidationError("模型引用的句段编号不在本窗口内或引用数量不符，未生成来源定位。")
            # A model may repeat an identical source ID when the evidence list
            # is emitted under a compact schema. Removing only exact duplicates
            # is provenance-preserving because it cannot add, broaden, or move
            # evidence. Unknown IDs and empty lists remain hard failures.
            unique_ids = list(dict.fromkeys(ids))
            duplicate_ids_removed += len(ids) - len(unique_ids)
            for key in unique_ids:
                span = spans[key]
                resolved.append({"page_number":span["page_number"],"start":span["start"],
                    "end":span["end"],"exact":span["text"],"stance":evidence["stance"],"source_span_id":key})
        if not resolved:
            raise ValidationError("模型陈述缺少原文句段编号。")
        statement["evidence"] = resolved
    result["source_span_resolution"] = {"protocol":packet.get('evidence_protocol',VERSION),"packet_hash":digest(packet),
        "spans":len(spans),"characters":sum(len(s["text"]) for s in spans.values()),
        "duplicate_span_ids_removed":duplicate_ids_removed}
    return result


def retry_claim_schema(schema):
    """Constrain the two required semantic fields in either stage-two wire format."""
    restricted = deepcopy(schema)
    fields = restricted["properties"]
    compact = "claims" in fields
    statement = fields["claims" if compact else "assertions"]["items"]["properties"]
    for key in (("t", "p") if compact else ("text", "predicate")):
        statement[key] = {**statement[key], "minLength": max(1, statement[key].get("minLength", 0))}
    return restricted


def retry_evidence_schema(schema):
    """Constrain every surviving claim to evidence, while still allowing zero claims."""
    restricted = deepcopy(schema)
    fields = restricted["properties"]
    key = "claims" if "claims" in fields else "assertions"
    statement = fields[key]["items"]["properties"]
    evidence = statement["ev" if key == "claims" else "evidence"]
    evidence["minItems"] = 1
    return restricted


def can_partition_ungrounded(ranges):
    """Allow smaller retries when two meaningful original passages can be separated."""
    sizes = [len(row["text"]) for row in ranges]
    total = sum(sizes)
    if total >= 512:
        return True
    lower = max(48, total // 4)
    text = "".join(row["text"] for row in ranges)
    boundaries = [m.end() for m in re.finditer(r"[。！？!?；;]|\.(?=\s|$)|\n", text)]
    position = 0
    for size in sizes[:-1]:
        position += size
        boundaries.append(position)
    return any(lower <= boundary <= total - lower for boundary in boundaries)


def missing_batch_evidence(output):
    """Recognize a decoded batch which proposed claims but cited no source at all."""
    if not isinstance(output, dict):
        return False
    compact = "claims" in output
    rows = output.get("claims" if compact else "assertions")
    if not isinstance(rows, list) or len(rows) < 2:
        return False
    text, evidence = ("t", "ev") if compact else ("text", "evidence")
    return all(isinstance(row, dict) and isinstance(row.get(text), str)
               and row[text].strip() and row.get(evidence) == [] for row in rows)


def drop_empty_claims(output):
    """Quarantine only structurally empty model claims.

    A blank claim cannot be published as scholarship. Dropping that malformed
    item is safer than inventing a predicate or carrying an unverifiable
    assertion forward. The remaining claims and their source IDs are left
    byte-for-byte intact, and the quarantine is recorded in limitations.
    """
    result = deepcopy(output)
    key = "claims" if isinstance(result.get("claims"), list) else "assertions"
    rows = result.get(key)
    if not isinstance(rows, list):
        return result, []
    kept, dropped = [], []
    text_key, predicate_key = ("t", "p") if key == "claims" else ("text", "predicate")
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not str(row.get(text_key) or "").strip() or not str(row.get(predicate_key) or "").strip():
            dropped.append(index)
        else:
            kept.append(row)
    if not dropped:
        return result, []
    result[key] = kept
    limitation_key = "lim" if key == "claims" else "limitations"
    limitations = result.get(limitation_key)
    if not isinstance(limitations, list):
        limitations = []
    limitations.append("已隔离结构字段为空的模型陈述（序号：" + ",".join(map(str, dropped)) + "）。")
    result[limitation_key] = limitations
    return result, dropped


EVIDENCE_RETRY_PROMPT = (
    " 每条保留的陈述必须列出至少一项本窗口来源编号及其证据立场。若残句不能独立支持完整陈述，"
    "保留可读的原文概要，将具体缺口记入限制字段，陈述数组可为空。不要根据邻句或常识补全残字。"
)

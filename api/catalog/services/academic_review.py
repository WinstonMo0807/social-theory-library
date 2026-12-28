"""D2 -> the existing editorial workflow. No publication authority or second review database."""
from uuid import UUID, uuid5
import re

from django.db import transaction
from rest_framework.exceptions import ValidationError

from catalog import models as m
from . import intelligence_changes as changes
from .academic_reading import ensure, digest
from .academic_units import VERSION, PROMPT, bind, packet, schema
from .intelligence_social import CODEBOOK_IDENTITY
from .knowledge_core import require_editor
from .knowledge_sources import require_revision_access
from .retrieval.academic_exact import live_scope
from .social_semantics import SCHEMA_VERSION

ORIGIN = "academic_compilation"
SPEECH = {"作者":"author_analysis", "译者":"translator_note", "引述":"paraphrase",
          "被引学者":"paraphrase", "受访者":"actor_category", "行动者":"actor_category"}
QUALIFIERS = {"成立条件":"condition", "地域":"scope", "群体":"scope", "观察单位":"scope",
              "分析单位":"scope", "例外":"exception", "比较对象":"scope"}


def active(revision, actor, stamp):
    """An editor's historical access does not authorize reuse in a current proposal."""
    require_editor(actor)
    require_revision_access(revision, actor, editorial=True)
    try:
        _,_,items=live_scope(actor,[str(revision.asset.edition_id)])
    except ValueError as exc:
        raise ValidationError("本版已不在读者可用的正式馆藏中。") from exc
    item,=items
    if (item["rev"]!=str(revision.pk) or item["revision"]!=stamp
            or item["asset"]!=str(revision.asset_id) or not revision.is_active):
        raise ValidationError("书目或原文修订已改变，请重新核引。")
    return item


def grounded_forms(term,evidence):
    """Recover the literal spelling of a line-wrapped CJK term inside each verified segment."""
    if not term:
        return []
    compact="".join(term.split())
    if not compact:
        raise ValidationError("术语缺少正文。")
    if re.fullmatch(r"[\u3400-\u9fff]+",compact):
        pattern=r"\s*".join(compact)
    else:
        # Never infer that Latin words belong together or merge separate words.
        pattern=r"(?<![A-Za-z0-9])"+r"\s+".join(map(re.escape,term.split()))+r"(?![A-Za-z0-9])"
    matcher=re.compile("(?=("+pattern+"))")
    forms=[]
    for i,row in enumerate(evidence):
        for segment in row["segments"]:
            for hit in matcher.finditer(segment["exact"]):
                start,end=hit.span(1)
                if end-start<=240:
                    forms.append(dict(evidence=f"e{i}",page=segment["page_number"],
                                      start=segment["start"]+start,end=segment["start"]+end,
                                      exact=hit.group(1)))
    return forms


def _context(unit, revision, evidence, reason, forms):
    keys=[f"e{i}" for i in range(len(evidence))]
    local={e["ref"]["id"]:keys[i] for i,e in enumerate(unit["evidence"])}
    pending=dict(semantic_status="uncertain",reason=reason)
    # The polarity of a reported sentence is not the author's stance toward it.
    attribution=dict(id="voice",proposition_id="claim",
        speech_mode=SPEECH.get(unit["voice"],"unknown"),stance="unknown",evidence=keys,**pending)
    qualifiers=[]
    for facet in unit["facets"]:
        kind=QUALIFIERS.get(facet["field"])
        if not kind or not facet["unique"]:
            continue
        key=local[facet["sentence"]]
        segment,=facet["ref"]["segments"]
        source,=evidence[int(key[1:])]["segments"]
        a,b=segment["start"]-source["start"],segment["end"]-source["start"]
        ensure(segment["page_number"]==source["page_number"] and
               0<=a<b<=len(source["exact"]) and digest(source["exact"][a:b])==segment["content_hash"],
               "changed_qualifier")
        qualifiers.append(dict(id=f"q{len(qualifiers)}",target_id="claim",kind=kind,
                               text=source["exact"][a:b],scope=facet["field"],evidence=[key],**pending))
    refs={}
    for form in forms:
        refs.setdefault(form["exact"],set()).add(form["evidence"])
    usages=[dict(id=f"use{i}",term=literal,language="und",evidence=sorted(matches),context_evidence=keys,
                 interpretation=unit["statement"],sense_candidates=[],**pending)
            for i,(literal,matches) in enumerate(refs.items())]
    return dict(schema_version=SCHEMA_VERSION,codebook=CODEBOOK_IDENTITY,source_revision_id=str(revision.pk),
                context_evidence=keys,processing_status="partial",semantic_status="uncertain",
                unresolved_reason=reason,attributions=[attribution],qualifiers=qualifiers,
                usages=usages,classifications=[])


def preview(book,revision,actor,unit,*,model,protocol,input_key):
    """Read-only proposal construction. Legacy material can be rehearsed but never submitted here."""
    item=active(revision,actor,book.source["revision"])
    ensure(all(book.source[k]==v for k,v in item.items()),"wrong_volume")
    ensure(unit["state"]=="machine_candidate" and not unit.get("owner") and
           unit["evidence"] and model and input_key and protocol,"missing_provenance")
    evidence=[]
    for entry in unit["evidence"]:
        proof=entry["ref"]
        exact=book.verify(proof)
        segments=[dict(page_number=s["page_number"],start=s["start"],end=s["end"],exact=t)
                  for s,t in zip(proof["segments"],exact,strict=True)]
        evidence.append(dict(stance=entry["role"],segments=segments))
    source=dict(protocol=protocol,model=model,input=input_key,unit=unit["id"],stamp=item["revision"],
                kind=unit["kind"],voice=unit["voice"],speaker=unit["speaker"],polarity=unit["stance"],
                term=unit["term"],question=unit["question"],scope=unit["scope"],flags=unit["review_flags"],
                facets=unit["facets"],proofs=[e["ref"]["id"] for e in unit["evidence"]],
                evidence_hash=digest(evidence),generated_text_hash=digest(unit["statement"]))
    reason="机器释义待核。原文位置已回查，须核实说话人、命题归属与限定。"
    if unit["review_flags"]:
        reason+=" 复核项 "+"、".join(unit["review_flags"])
    forms=grounded_forms(unit["term"],evidence)
    # Preserve the textual addresses, not another duplicate quotation in the provenance object.
    source["term_locations"]=[{k:v for k,v in f.items() if k!="exact"} for f in forms]
    if unit["term"] and not forms:
        reason+=" 术语形式未核实。"
    context=_context(unit,revision,evidence,reason,forms)
    request=uuid5(UUID(item["rev"]),digest(["academic-proposal-1",source,context["codebook"]]))
    claim,patch,block=[str(uuid5(request,k)) for k in ("assertion","wiki","block")]
    payload=dict(text=unit["statement"],category="proposition",expression="paraphrase",predicate="",
                 participants=[],evidence=evidence,conditions={"scope":unit["scope"]} if unit["scope"] else {},
                 social_context=context,academic_source=source)
    proposals=[dict(id=claim,kind="assertion",dependencies=[],payload=payload),
        dict(id=patch,kind="wiki_patch",dependencies=[claim],payload=dict(
            work_id=item["work"],block_id=block,operation="add",reason=reason,
            block=dict(id=block,type="analysis",text=unit["statement"],
                       references=[dict(type="assertion",id={"change_item":claim})])))]
    changes.validate_machine_proposals(revision,proposals,actor)
    active(revision,actor,item["revision"])
    return request,proposals


def from_window(book,plan,index,raw,model,actor):
    """Recompute candidate identity and all quotations from the current planned input."""
    revision=m.DocumentRevision.objects.select_related("asset__edition").get(pk=book.source["rev"])
    active(revision,actor,book.source["revision"])
    ensure(plan==book.plan(lambda:None,plan["width"]) and type(index) is int
           and 0<=index<len(plan["parts"]),"changed_plan")
    data,proofs=packet(book,plan,index)
    part=plan["parts"][index]
    key=digest([VERSION,model,book.snapshot,part,PROMPT,schema(len(proofs)),data])
    result=bind(book,part,raw,proofs,model,key)
    if result["status"]!="有成果":
        return revision,{}
    entries={row["id"]:preview(book,revision,actor,row,model=model,protocol=VERSION,input_key=key)
             for row in result["units"]}
    return revision,entries


@transaction.atomic
def submit_window(book,plan,index,raw,model,actor,unit_ids):
    """Explicit internal editorial action only. No automatic acceptance or publication."""
    revision,entries=from_window(book,plan,index,raw,model,actor)
    if not unit_ids or len(unit_ids)!=len(set(unit_ids)) or not set(unit_ids)<=entries.keys():
        raise ValidationError("仅可送审当前读段内有原文依据的独立候选。")
    result=[]
    for key in unit_ids:
        request,proposals=entries[key]
        result.append(changes.submit_draft(revision,proposals,actor,request_id=request,origin=ORIGIN))
    active(revision,actor,book.source["revision"])
    return result


def validate_pending(changeset,items,actor):
    """Recheck gated writes after review, including a wiki-only second transaction."""
    assertions=[row for row in items if row.kind=="assertion"]
    patches=[row for row in items if row.kind=="wiki_patch"]
    if len(items)!=2 or len(assertions)!=1 or len(patches)!=1:
        raise ValidationError("缺少配套的陈述或知识页草稿。")
    assertion,patch=assertions[0],patches[0]
    payload=assertion.payload
    source=payload.get("academic_source") or {}
    revision=changeset.document_revision
    live=active(revision,actor,source.get("stamp"))
    if (source.get("protocol")!=VERSION or source.get("evidence_hash")!=digest(payload.get("evidence"))
            or not payload.get("social_context") or payload.get("operation") or payload.get("supersedes_id")):
        raise ValidationError("候选依据已变或缺少归属，请从原文重新送审。")
    wiki=patch.payload
    block=wiki.get("block",{})
    if (wiki.get("work_id")!=live["work"] or wiki.get("page_id") or wiki.get("entity_id")
            or wiki.get("operation")!="add" or block.get("id")!=wiki.get("block_id")
            or block.get("references")!=[dict(type="assertion",id={"change_item":str(assertion.pk)})]):
        raise ValidationError("知识页与来源作品或陈述不匹配。")
    if not wiki.get("human_edited") and block.get("text")!=payload["text"]:
        raise ValidationError("陈述已经修订，知识页草稿需要同步复核。")
    changes.validate_machine_proposals(revision,[dict(id=str(assertion.pk),kind="assertion",
                                       payload=payload,dependencies=[])],actor)
    if assertion.application:
        obj=m.Assertion.objects.filter(pk=assertion.application.get("id")).first()
        if not obj or obj.status=="withdrawn" or obj.origin.get("academic_source")!=source:
            raise ValidationError("原陈述已经失效，请停止采用关联区块。")

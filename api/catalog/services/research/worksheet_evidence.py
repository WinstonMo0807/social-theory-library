"""Evidence notes for existing private, machine-owned worksheets of public editions.

A group is a navigational fact about identical citations and their recorded uses.
Neither a common source nor different roles imply agreement or disagreement.
"""
from collections import defaultdict
from copy import copy
from dataclasses import dataclass
from uuid import UUID

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from ..retrieval import ordered_wiki as wiki
from . import book_review, reading_attribution as attribution, scope_evidence as scope, worksheet_review

VERSION = "worksheet-evidence-1"
NOTICE = "同一处原文只算一处来源。以下用途均为机器建议，须分别核对发言者、条件和论证。"


def location(book, ref):
    book.verify(ref)
    ensure(all(ref[k]==book.source[k] for k in ("asset","edition","rev")), "foreign_reference")
    links = []
    for s in ref["segments"]:
        n=s["page_number"]
        url=f'https://books.winstonmo.com/reader/{UUID(ref["asset"])}?page={n}&revision={UUID(ref["rev"])}'
        links.append(f'[第 {n} 页，字符 {s["start"]}–{s["end"]}]({url})')
    return "、".join(links)


def annotate(book, node, proofs, finding):
    reasons=set(finding["reasons"])
    lines=[]
    risks=sorted(attribution.CAUTION & reasons)
    if risks:
        lines.append(worksheet_review.NOTICE+"、".join(attribution.SIGNS[k] for k in risks)+"。仅供复核。")
    if reasons & {"part","mixed","anomaly","contents"}:
        lines.append("请区分标题、正文及原文异常，勿单凭题名确定观点。")
    seen=set()

    def anchor(label, pid):
        if not pid or pid in seen:
            return ""
        seen.add(pid)
        ensure(pid in node["refs"],"detached_scope")
        return label+location(book,proofs[pid])

    fields=defaultdict(list)
    if node["group"]=="structured":
        for f in node["fields"]:
            fields[f["where"]].append((f["field"] or "未识别项")+anchor(" ",f["id"]))
        for state,labels in fields.items():
            lines.append("、".join(labels)+" · "+scope.LABEL[state])
    elif node["group"]!="empty":
        lines.append("范围核引 · "+scope.LABEL[node["group"]]+anchor(" ",node["occurrence"]))
    if "full" in node["tags"]:
        lines.append("范围字段已用满，请核对末项是否写全。")
    for hit in node["hits"]:
        mark=anchor("",hit["id"])
        if mark:
            where={"selected":"选段内","partial":"只选了部分","elsewhere":"同句未选处"}[hit["where"]]
            caution="，请核归属和语气" if hit["warning"] else ""
            lines.append(f'补查{scope.KINDS[hit["kind"]]}措辞（{where}{caution}）{mark}')
    if seen:
        lines.append("位置只供回读，是否限制本稿的判断仍待核。")
    return "".join("\n\n> "+s for s in lines)


@dataclass
class Result:
    page: dict
    graph: ResearchLinks
    scope: dict


def project(book, records, sheet, findings, visible, check, *, withdrawn=()):
    """Rebuild from authorized records. No title, owner text or indirect count of a hidden sibling."""
    check()
    ensure(book.source["access"]=="public" and sheet.spec["status"]=="draft"
           and sheet.spec["page_metadata"]["origin"]=="stl_machine_draft","wrong_destination")
    denied=frozenset(withdrawn)
    source=sheet.render()
    authority=frozenset(visible)
    units=set(sheet.blocks)
    ensure(units==sheet.graph.nodes.keys() and units<=findings.keys(),"missing_findings")
    eligible={u for u in units & authority if not findings[u]["hold"]}
    view=book_review.EditionReview(book,records,eligible,check)
    ensure(view.entries.keys()==eligible,"unknown_unit")
    audit=scope.project(view,records,check,withdrawn=denied)
    retained={n["target"]:n for n in audit.graph.nodes.values()}
    entries=[]
    verified=set()
    # Read the block and its dependencies from the same edition and packet as the scope.
    model=wiki.oc.project(book,records)
    notes={}
    for uid,entry in view.entries.items():
        if uid not in retained:
            continue
        check()
        finding=findings[uid]
        node=retained[uid]
        ensure(finding["record"]==node["record"] and finding["voice"]=="未明"
               and finding["publication_eligible"] is finding["retrieval_eligible"] is False
               and finding["section"]==sheet.sections[uid],"wrong_finding")
        note=model.notes[uid]
        ensure(sheet.blocks[uid]==wiki._block(book,entry,note),"wrong_block")
        notes[uid]=note[:16]
        refs=set(sheet.graph.nodes[uid]["refs"])|set(node["refs"])|{node["id"],digest(finding)}
        refs.discard(uid)
        verified.update(refs)
        entries.append(dict(id=uid,kind="wiki_block",state="machine_draft",refs=sorted(refs),
                            publication_eligible=False,retrieval_eligible=False))
    live=ResearchLinks(entries,verified,withdrawn=denied).nodes
    ensure(len(set(notes.values()))==len(notes),"ambiguous_note")
    by_entry=defaultdict(list)
    for pid,uses in view.citations.items():
        rows=[[uid,role] for uid,role in uses if uid in live]
        if len(rows)<2:
            continue
        check()
        shared=dict(kind="shared_excerpt",state="machine_draft",parents=[u for u,_ in rows],
                    refs=[pid],roles=rows,publication_eligible=False,retrieval_eligible=False)
        entries.append(dict(shared,id=digest(shared)))
    graph=ResearchLinks(entries,verified,withdrawn=denied)
    appendix=[]
    for group in graph.collection(kind="shared_excerpt"):
        pid,=group["refs"]
        labels=[]
        for uid,role in group["roles"]:
            ensure(uid in live and (uid,role) in view.citations[pid],"missing_member")
            by_entry[uid].append(group["id"])
            labels.append(f'{notes[uid]}（{wiki.ROLES[role]}）')
        ref=next(p["ref"] for p in view.entries[uid]["selected"] if p["ref"]["id"]==pid)
        appendix.append("- "+location(book,ref)+" · 核读编号 "+"、".join(labels))
    annotated=copy(sheet)
    annotated.blocks=dict(sheet.blocks)
    for uid in live:
        annotated.blocks[uid]+=annotate(book,retained[uid],audit.proofs,findings[uid])
    page=annotated.render(units-live.keys())
    draft=page["draft"]
    body=draft["content"]
    if appendix:
        body+="\n\n## 共引原文与各稿用法\n\n"+NOTICE+"\n\n"+"\n".join(appendix)
    deps=[[uid,digest([VERSION,graph.nodes[uid],by_entry[uid],annotated.blocks[uid]])]
          for uid in sheet.blocks if uid in live]
    ensure([uid for uid,_ in draft["dependencies"]]==[uid for uid,_ in deps] and
           all(body.count(block)==int(uid in live) for uid,block in sheet.blocks.items()),"wrong_projection")
    draft.update(content=body,dependencies=deps,revision=digest([body,deps]))
    check()
    ensure(frozenset(withdrawn)==denied and frozenset(visible)==authority and sheet.render()==source
           and book.source["access"]=="public","moved")
    return Result(page,graph,{uid:retained[uid] for uid in live})

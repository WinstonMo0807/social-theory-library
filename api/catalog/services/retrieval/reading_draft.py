"""Render one internal reading page on demand. No publication, export or second source of truth."""
from dataclasses import dataclass

from ..academic_notebook import _projection, _text
from ..academic_reading import digest, ensure
from ..academic_wiki import page_link
from .ordered_compilation import FUNCTIONS

ROLES = {v:k for k,v in FUNCTIONS.items()}


@dataclass(frozen=True)
class Draft:
    block: str
    version: str
    content: str
    sources: tuple
    state: str = "machine_draft"
    publication_eligible: bool = False


def compose(readings, unit, note, recheck, *, related=()):
    """Use the actual second-pass unit and its original block ID, never a paraphrase of a paraphrase."""
    before = readings.sync()
    uid = unit["id"]
    page = readings.get(uid)
    ensure(page and digest({k:v for k,v in unit.items() if k!="id"})==uid and
           unit["state"]=="machine_candidate" and unit["approval"]=="unreviewed"
           and not unit.get("owner") and not any(unit[k] for k in
               ("retrieval_eligible","publication_eligible","speaker_verified")),
           "unavailable_draft")
    index = readings.index
    original = dict(unit, refs=[v["ref"]["id"] for v in unit["evidence"]])
    expected = _projection("wiki_block",[original],about=uid,edition=unit["edition"])
    ensure(note==expected["id"] and note in index.graph.nodes[uid]["refs"], "wrong_block")
    selected = {v["ref"]["id"]:v for v in unit["evidence"] if v["role"]!="context"}
    ensure(set(selected)==set(page.originals) and all(v["role"] in ROLES for v in selected.values()),
           "missing_evidence")
    ensure(len(related)==len(set(related)) and set(related)<={k for k,_,_ in page.comparisons},
           "unavailable_comparison")
    citations = {}
    def cite(pid):
        ref=index.guide.positions[pid]["proof"]
        ensure(ref["id"]==pid and recheck(ref) is True, "stale_proof")
        citations[pid]=digest(ref)
        return " ".join(f'[{s["page_number"]} 页 {s["start"]}–{s["end"]}]'
                        f'({page_link(dict(ref,segments=[s]))})' for s in ref["segments"])
    text = ["# "+_text(unit["question"]), "", "机器核读稿 · 拟问、释义与归属均未审定", "",
            _text(unit["statement"])+" ^"+note, "",
            "拟定范围 · "+_text(unit["scope"] or "未明"), "",
            "发言者待核 · "+_text(unit["suggested_voice"] or "未明"), "",
            "## 需要核对的原文", ""]
    for pid,entry in selected.items():
        ensure(index.guide.positions[pid]["proof"]==entry["ref"] and
               entry["ref"]["edition"]==unit["edition"],"substituted_source")
        text.append("* "+ROLES[entry["role"]]+" "+cite(pid))
    if related:
        text.extend(["","## 同词对读线索","","同一措辞可能含义不同，须另核比较条件与学术关系。",""])
        for edge,src,dst in page.comparisons:
            if edge in related:
                ensure(src in selected, "wrong_origin")
                text.append("* 从 "+cite(src)+" 回查 "+cite(dst))
    ensure(readings.sync()==before and readings.get(uid)==page, "changed_during_render")
    content="\n".join(text)
    sources=tuple(sorted(citations.items()))
    return Draft(note,digest([note,page.version,content,sources]),content,sources)

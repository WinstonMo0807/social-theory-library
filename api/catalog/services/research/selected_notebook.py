"""A selection of machine blocks, with one revision-locked block per distinct source.
Only for the local authorized review desk after a fresh replay. No note store.
"""
from collections import defaultdict
import re

from ..academic_notebook import Notebook, _text
from ..academic_reading import digest, ensure
from ..academic_wiki import page_link
from . import reading_attribution, scope_evidence
from .book_review import ROLES

VERSION = "selected-evidence-4"
MAXIMUM = 24


def selected(keys):
    ensure(type(keys) is list and 0 < len(keys) <= MAXIMUM
           and all(type(k) is str and re.fullmatch("[a-f0-9]{64}", k) for k in keys)
           and len(set(keys)) == len(keys), "invalid_selection")
    return keys


def cautions(finding, scope):
    ensure(not finding["hold"] and finding["voice"]=="未明" and not finding["publication_eligible"]
           and not finding["retrieval_eligible"] and scope["approval"]=="unreviewed"
           and not scope["speaker_verified"],"not_reviewable")
    lines = ["范围核引 · " + scope_evidence.LABEL[scope["group"]]]
    if "full" in scope["tags"]:
        lines.append("范围字段已用满，末项可能未写全。")
    if any(hit["where"] in ("partial","elsewhere") for hit in scope["hits"]):
        lines.append("所引原句还含未完整选入的范围措辞，请回页核对。")
    if finding["reasons"]:
        lines.append("请复查 · " + "、".join(reading_attribution.SIGNS[k] for k in finding["reasons"]))
    return lines


def cards(view, title, query, check, findings, records):
    """Reuse canonical Wiki block identities. No counts or links belonging to unchosen cards."""
    book = view.book
    ensure(book.source["access"] == "public", "not_public")
    scopes = {}
    for record in records:
        check()
        if record["id"] in view.packets:
            for node,_ in scope_evidence.inspect(view,record,check):
                ensure(node["target"] not in scopes,"duplicate_scope")
                scopes[node["target"]] = node
    ensure(scopes.keys()==view.entries.keys() and scopes.keys()<=findings.keys(),"incomplete_review")
    for uid, entry in view.entries.items():
        check()
        if findings[uid]["hold"]:
            continue
        u = entry["unit"]
        ensure(uid == digest({k:v for k,v in u.items() if k != "id"})
               and u["state"] == "machine_candidate" and u["approval"] == "unreviewed"
               and u.get("owner") is None and not u["speaker_verified"]
               and not u["publication_eligible"] and not u["retrieval_eligible"], "unavailable_draft")
        text = "\n".join(["拟问 · " + u["question"], "机器释义 · " + u["statement"],
                          "拟定范围 · " + (u["scope"] or "未明"),
                          "发言者建议 · " + u["suggested_voice"] + "（未核实）",
                          "语气建议 · " + u["stance"], *cautions(findings[uid],scopes[uid])])
        if u["revisit"]:
            text += "\n还有原文需要补读。"
        if query and query not in text and query not in u["kind"] and not any(
                query in "".join(book.verify(p["ref"])) for p in entry["selected"]):
            continue
        note = Notebook([u], {u["edition"]:book})
        refs,selected_evidence = [],[]
        for p in entry["selected"]:
            ref = p["ref"]
            ensure(ref == note.proofs[ref["id"]] and p["role"] in ROLES, "changed_evidence")
            book.verify(ref)
            refs.append((ref,ROLES[p["role"]]))
            selected_evidence.append(dict(ref=ref,role=p["role"]))
        ensure(selected_evidence and selected_evidence==[p for p in u["evidence"] if p["role"]!="context"],
               "changed_selection")
        yield dict(id=note.notes[uid],title=title,kind=u["kind"],text=text,evidence=refs)


def shared_ranges(refs,fragments):
    """Sweep half-open intervals on each original page. Only selected, nonblank text can be shared."""
    ensure(refs.keys()==fragments.keys(),"different_selection")
    pages = defaultdict(lambda:defaultdict(list))
    for rid,ref in refs.items():
        ensure(len(ref["segments"])==len(fragments[rid]) and rid==digest([ref["rev"],[
               (s["page_id"],s["start"],s["end"],s["content_hash"]) for s in ref["segments"]]]),
               "changed_proof")
        for s,text in zip(ref["segments"],fragments[rid],strict=True):
            a,b = s["start"],s["end"]
            ensure(b-a==len(text)>0 and digest(text)==s["content_hash"],"changed_fragment")
            page = tuple(ref[k] for k in ("work","edition","asset","rev","revision"))+(
                   s["page_id"],s["page_number"])
            pages[page][a].append((rid,text))
            pages[page][b].append((rid,None))
    for page,events in pages.items():
        active = {}
        previous = 0
        for pos in sorted(events):
            if len(active)>1:
                pieces = {text[previous-a:pos-a] for a,text in active.values()}
                ensure(len(pieces)==1,"inconsistent_overlap")
                if pieces.pop().strip():
                    yield page[-1],previous,pos,frozenset(active)
            for rid,text in sorted(events[pos],key=lambda pair:pair[1] is not None):
                if text is None:
                    ensure(rid in active,"unbound_end")
                    del active[rid]
                else:
                    ensure(rid not in active,"overlapping_segments")
                    active[rid] = pos,text
            previous = pos


def same_sentences(refs,parents):
    """Retain the original sentence as a boundary, not an extra quotation or a new judgment."""
    ensure(refs.keys()==parents.keys(),"different_selection")
    groups = defaultdict(list)
    for rid,ref in refs.items():
        parent = parents[rid]
        ensure(all(ref[k]==parent[k] for k in ("edition","work","rev","revision","asset"))
               and all(any(x["page_id"]==s["page_id"] and x["page_number"]==s["page_number"]
                           and x["start"]<=s["start"]<s["end"]<=x["end"]
                           for x in parent["segments"]) for s in ref["segments"]),"foreign_parent")
        groups[parent["id"]].append(rid)
    return [members for members in groups.values() if len(members)>1]


def render(rows, keys, *, fragments=None, parents=None):
    """A closed subgraph. Human-readable links work even without a block-aware editor."""
    selected(keys)
    cards_by_id = {c["id"]:c for c in rows}
    ensure(len(rows)==len(cards_by_id)==len(keys) and cards_by_id.keys()==set(keys),"changed_selection")
    out = ["# STL · 引据核读", "", "机器工作稿，未经学术审核。请核对发言者和论证条件。",
           "链接指向选取时的正文修订。字符区间从零开始，含起点，不含终点。", ""]
    refs, numbers = {}, {}
    uses = defaultdict(list)
    for i, key in enumerate(keys,1):
        card = cards_by_id[key]
        out.extend([f"## 稿 {i} · " + _text(card["title"]), ""])
        # Each backlink lands on the whole reading, not on its category alone.
        paragraph = [card["kind"],*card["text"].splitlines()]
        out.extend(["  \n".join(_text(line) for line in paragraph) + " ^" + key,""])
        for ref,role in card["evidence"]:
            rid = ref["id"]
            ensure(re.fullmatch("[a-f0-9]{64}",rid) and rid not in cards_by_id
                   and refs.setdefault(rid,ref)==ref,"changed_proof")
            uses[rid].append((i,key,role))
            number = numbers.setdefault(rid,len(numbers)+1)
            out.append(f"* {role} [[#^{rid}|引据 {number}]]")
        out.append("")
    out.extend(["## 原页定位", "", "多稿共引只计一处原文。每项作用均须单独核查。", ""])
    for n,(rid,ref) in enumerate(refs.items(),1):
        locations=[]
        for s in ref["segments"]:
            page = page_link(dict(ref,segments=[s]))
            locations.append(f'[PDF 第 {s["page_number"]} 页]({page}) · 字符 {s["start"]}–{s["end"]}')
        out.extend([f"引据 {n} · " + "  \n".join(locations) + " ^" + rid, ""])
        if len({role for _,_,role in uses[rid]})>1:
            out.append("同一处引据在所选稿件中的用途不同，请分别核对。")
        out.extend(f"* [[#^{key}|稿 {i}]] · {role}" for i,key,role in uses[rid])
        out.append("")
    if parents is not None:
        groups = same_sentences(refs,parents)
        if groups:
            out.extend(["## 同句不同选段", "",
                        "请并读同一句中的不同选段，核对省略的条件、转述与反驳。各稿的解释仍需分别判断。", ""])
            for members in groups:
                out.append("* 同一原句 · " + "、".join(
                    f"[[#^{rid}|引据 {numbers[rid]}]]" for rid in members))
            out.append("")
    if fragments is not None:
        shared = list(shared_ranges(refs,fragments))
        if shared:
            out.extend(["## 引据重叠处", "",
                        "下列选段共用部分原文。请回原页比较各自截取的范围，勿重复计算共用部分。",""])
        for n,a,b,members in shared:
            links = "、".join(f"[[#^{rid}|引据 {numbers[rid]}]]" for rid in sorted(members,key=numbers.get))
            out.append(f"* PDF 第 {n} 页 · 字符 {a}–{b} · {links}")
        if shared:
            out.append("")
    body = "\n".join(out)
    ensure(len(body.encode())<=256*1024,"too_large")
    return body

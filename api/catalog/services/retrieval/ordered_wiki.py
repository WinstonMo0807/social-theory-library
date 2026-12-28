"""Regenerable private Wiki pages for the second reading of a public edition."""
from collections import defaultdict
from uuid import UUID

from ..academic_links import ResearchLinks
from ..academic_notebook import _text
from ..academic_reading import digest, ensure
from . import ordered_compilation as oc


ROLES = {v: k for k, v in oc.FUNCTIONS.items()}
NOTICE = ("机器整理的原文核读草稿，未经学术审核。以下问题和释义由模型提出，发言归属待核。"
          "链接指向当前核读所据版本，字符位置从零开始，不含终点。")


def selected_dependencies(view, entry):
    """A whole-sentence excerpt still exists when no separate argument edge is justified."""
    unit=entry["unit"]
    uid=unit["id"]
    node=view.graph.nodes[uid]
    ensure(all(node[k]==v for k,v in unit.items()), "different_interpretation")
    actual=[dict(role=p["role"],ref=p["ref"]) for p in entry["selected"]]
    ensure(actual and actual==[e for e in unit["evidence"] if e["role"]!="context"],"wrong_evidence")
    excerpts={}
    for choice in entry["selected"]:
        ref=choice["ref"]
        pid=ref["id"]
        anchors=[n for n in view.graph.backlinks(pid) if n["kind"]=="引据" and
                 n["evidence"]==[dict(role="source",ref=ref)]]
        ensure(len(anchors)==1 and pid not in excerpts,"unbound_excerpt")
        excerpts[pid]=anchors[0]["id"]
    roles={excerpts[p["ref"]["id"]]:p["role"] for p in entry["selected"]}
    result=set(roles)
    for edge in view.graph.backlinks(uid):
        if edge["kind"]=="relation" and edge["target"]==uid:
            ensure(roles.get(edge["subject"])==edge["predicate"],"unbound_relation")
            result.add(edge["id"])
    return result


def _block(book, entry, note):
    u = entry["unit"]
    ensure(u["approval"] == "unreviewed" and u["voice"] == "未明" and u["state"] == "machine_candidate"
           and u["question_source"] == "machine" and not u.get("owner"), "unavailable_unit")
    ensure(any(p["role"]=="supports" for p in entry["selected"]), "wrong_evidence")
    lines = ["### " + _text(u["question"]), "",
             f'候选{_text(u["kind"])} · {_text(u["stance"])} · {_text(u["statement"])}', "",
             "范围 · " + (_text(u["scope"]) or "未写明，需查原书"), "",
             "发言者待核 · 模型建议为" + _text(u["suggested_voice"]), ""]
    if u["revisit"] or "check_omissions" in u["review_flags"]:
        lines.extend(["请补查可能漏读的引述、限定、反例或修正。", ""])
    for p in entry["selected"]:
        ref = p["ref"]
        book.verify(ref)
        parts = []
        for s in ref["segments"]:
            n = s["page_number"]
            url = f'https://books.winstonmo.com/reader/{UUID(ref["asset"])}?page={n}&revision={UUID(ref["rev"])}'
            parts.append(f'[第 {n} 页，字符 {s["start"]}–{s["end"]}]({url})')
        lines.append("- 待核" + ROLES[p["role"]] + " · " + "、".join(parts))
    lines.extend(["", "核读编号 " + note[:16]])
    return "\n".join(lines)


class ReadingPage:
    """A stable range of section numbers. Do not infer an intellectual connection."""
    def __init__(self, book, records, run, check, *, sections=None, title=""):
        src = book.source
        ensure(src.get("access") == "public" and type(run) is int and run >= 0 and records, "unavailable_source")
        view = oc.project(book, records)
        key = digest(["ordered-wiki-1", src["edition"], src["rev"], run])
        self.spec = dict(slug="stl-d2-auto-"+key[:24],
            title=f'原著核读 · 版本 {src["edition"][:8]} · 第 {run+1} 组（机器待核）',
            page_type="comparison", status="draft",
            page_metadata=dict(origin="stl_machine_draft", protocol="d2-passage-1", projection=key))
        self.heading = _text(title)
        self.sections = {}
        self.blocks = {}
        nodes, verified = [], set()
        for record in records:
            check()
            origin = record["source"]
            shared = {src[k] for k in ("work","edition","rev","revision","asset","scope") if k in src}
            shared.update([record["id"], origin["initial"], origin["initial_response"],
                           origin["input"], origin["response"], origin["model"]])
            if origin.get("retry_of"):
                shared.add(origin["retry_of"])
            for ref in record["context"]:
                shared.add(ref["id"])
                shared.update(s["page_id"] for s in ref["segments"])
            for entry in record["entries"]:
                unit = entry["unit"]
                uid = unit["id"]
                note = view.notes[uid]
                refs = shared | {uid, note}
                for p in entry["selected"]:
                    refs.update([p["parent"]["id"], p["ref"]["id"]])
                    refs.update(s["page_id"] for s in p["ref"]["segments"])
                refs.update(selected_dependencies(view,entry))
                # Bind every sentence available to the model, including context
                # and omitted objections. Only selected clauses are citation links.
                ensure(uid not in self.blocks, "duplicate_unit")
                self.sections[uid] = sections[origin["initial"]] if sections is not None else run
                self.blocks[uid] = _block(book, entry, note)
                nodes.append(dict(id=uid, kind="wiki_block", state="machine_draft", refs=sorted(refs)))
                verified.update(refs)
        self.graph = ResearchLinks(nodes, verified)
        ensure(self.blocks and self.graph.nodes.keys() == self.blocks.keys(), "incomplete_blocks")

    def render(self, withdrawn=()):
        off = set(withdrawn)
        held = self.graph.affected(off) | off
        selected = [uid for uid in self.blocks if uid not in held]
        lines = [NOTICE]
        previous = None
        if selected and self.heading:
            lines.append("## " + self.heading)
        for uid in selected:
            current = self.sections[uid]
            if current != previous:
                lines.append(f"## 目录区间 {current+1} · 已读部分")
                previous = current
            lines.append(self.blocks[uid])
        if not selected:
            lines.append("当前没有可用依据，请重新核对原文。")
        content = "\n\n".join(lines)
        deps = [[uid, digest(self.graph.nodes[uid]["refs"])] for uid in selected]
        version = dict(content=content, dependencies=deps, revision=digest([content, deps]),
                       status="draft", publication_eligible=False, retrieval_eligible=False)
        return dict(spec=self.spec, draft=version)


def pages(book, records, queue, title, check):
    """Group by stable positions, never by the count of still-visible entries."""
    ensure(queue["snapshot"] == book.snapshot and book.source.get("access") == "public", "wrong_scope")
    sections, groups = {}, defaultdict(list)
    for i, run in enumerate(queue["runs"]):
        for packet in run["packets"]:
            ensure(packet["input"] not in sections, "ambiguous_packet")
            sections[packet["input"]] = i
    previous = -1
    for record in records:
        at = sections[record["source"]["initial"]]
        ensure(at >= previous and record["source"]["model"] == queue["model"], "wrong_order")
        previous = at
        if record["entries"]:
            groups[at // 10].append(record)
    for group, parts in groups.items():
        yield ReadingPage(book, parts, group, check, sections=sections, title=title)

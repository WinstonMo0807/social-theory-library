"""Read-only checks of the proposed uses of a quotation in the whole-book branch.

Call with records rebound to an authorized volume. Only exact source identifiers
can group different uses. A missing scope is a question for the reader.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from ..retrieval.ordered_compilation import FUNCTIONS

VERSION = "book-review-1"
KNOWLEDGE = "book-knowledge-1"
STATUS = "book-knowledge.status.jsonl"
FOCUS = dict(roles="用法不同", shared="多稿共引", scope="范围未明", revisit="需要补读", all="全部工作稿")
ROLES = {value:key for key,value in FUNCTIONS.items()}


def active(branch, head, report):
    """The receipt may hide drafts. It grants no permission to open a volume."""
    result = report["result"]
    ensure(report["version"] == result["version"] == KNOWLEDGE
           and report["source"] == branch["checkpoint"] and branch["state"] == "private_compilation"
           and report["state"] == head["state"] == "private_only"
           and digest(report) == head["checkpoint"] and head["counts"] == report["counts"]
           and report["counts"]["drafts"] == branch["counts"]["drafts"]
           and report["counts"]["active"] == len(result["units"]) and isinstance(result["units"],dict),
           "stale_knowledge")
    return result["units"].keys()


class EditionReview:
    """One card per reading packet, or per shared quotation across interpretations."""
    def __init__(self, book, records, visible, check):
        self.book = book
        self.entries = {}
        self.packets = defaultdict(list)
        self.citations = defaultdict(list)
        self.lines = {}
        self.parents = {}
        for record in records:
            check()
            ensure(record["source"]["edition"] == book.source["edition"] and
                   record["id"] == digest({k:v for k,v in record.items() if k!="id"}), "wrong_record")
            context = {p["id"]:p for p in record["context"]}
            for entry in record["entries"]:
                u = entry["unit"]
                uid = u["id"]
                if uid not in visible:
                    continue
                ensure(uid not in self.entries and u["state"]=="machine_candidate"
                       and u["approval"]=="unreviewed" and not u.get("owner")
                       and u["voice"]=="未明" and not u["speaker_verified"]
                       and not u["publication_eligible"] and not u["retrieval_eligible"]
                       and u["edition"]==book.source["edition"]
                       and digest({k:v for k,v in u.items() if k!="id"})==uid, "wrong_draft")
                self.entries[uid] = entry
                self.packets[record["id"]].append(uid)
                actual = [dict(role=p["role"],ref=p["ref"]) for p in entry["selected"]]
                ensure(actual and actual==[p for p in u["evidence"] if p["role"]!="context"]
                       and len(actual)==len({p["ref"]["id"] for p in actual}), "changed_roles")
                for p in entry["selected"]:
                    pid, parent = p["ref"]["id"], p["parent"]["id"]
                    ensure(p["role"] in ROLES and context.get(parent)==p["parent"] and
                           self.parents.setdefault(pid,parent)==parent, "different_parent")
                    self.citations[pid].append((uid,p["role"]))
                ids = {p["parent"]["id"] for p in entry["selected"]} | set(u["revisit"])
                ensure(ids <= context.keys(), "missing_context")
                for mid in ids:
                    ensure(self.lines.setdefault(mid,context[mid])==context[mid], "different_line")

    def groups(self, focus):
        ensure(focus in FOCUS, "unknown_filter")
        if focus in ("roles","shared"):
            for pid, rows in self.citations.items():
                if len(rows)>1 and (focus=="shared" or len({role for _,role in rows})>1):
                    yield pid, tuple(uid for uid,_ in rows)
        else:
            for group in self.packets.values():
                chosen = []
                for uid in group:
                    unit = self.entries[uid]["unit"]
                    if (focus=="all" or (focus=="scope" and not unit["scope"].strip())
                            or (focus=="revisit" and unit["revisit"])):
                        chosen.append(uid)
                if chosen:
                    yield None, tuple(chosen)

    def cards(self, focus, query, check):
        for pid, chosen in self.groups(focus):
            check()
            labels = {}
            refs = {}
            def label(ref, kind):
                k = ref["id"]
                ensure(refs.setdefault(k,ref)==ref, "different_proof")
                if k not in labels:
                    labels[k] = [len(labels)+1, []]
                n, uses = labels[k]
                if kind not in uses:
                    uses.append(kind)
                return n

            text = []
            if pid:
                ref = next(p["ref"] for p in self.entries[chosen[0]]["selected"] if p["ref"]["id"]==pid)
                label(ref, "共引原文")
                text.append("逐项判断下列释义如何使用同一处原文。用法不同可以同时成立。")
            for i, uid in enumerate(chosen,1):
                entry = self.entries[uid]
                u = entry["unit"]
                uses = []
                for p in entry["selected"]:
                    num = label(p["ref"], "所选原文")
                    parent = label(p["parent"], "完整原句")
                    uses.append(f'{ROLES[p["role"]]}〔{num}〕' +
                                (f'（原句〔{parent}〕）' if num!=parent else ""))
                text.extend([f'{i} · {u["question"]}', u["statement"], "、".join(uses),
                             "范围 · "+(u["scope"].strip() or "待查对象、时地、条件和比较范围"),
                             f'发言者待核 · 机器建议为{u["suggested_voice"]}'])
                if u["revisit"]:
                    targets = [label(self.lines[mid],"待补读") for mid in u["revisit"]]
                    text.append("另查语境 " + "、".join(f"〔{n}〕" for n in targets))
                text.append("")
            evidence = [(refs[k],f'〔{n}〕'+" · ".join(uses)) for k,(n,uses) in labels.items()]
            # Search only the original segments or a question/interpretation actually on this card.
            matches = not query or any(query in self.entries[u]["unit"][field]
                                       for u in chosen for field in ("question","statement"))
            for ref,_ in evidence:
                original = "".join(self.book.verify(ref))
                matches = matches or query in original
            if matches:
                yield dict(id=digest([VERSION,self.book.snapshot,focus,pid,chosen]),
                           kind=f'{FOCUS[focus]} · {len(chosen)} 份机器释义，待核',
                           text="\n".join(text).strip(), evidence=evidence)

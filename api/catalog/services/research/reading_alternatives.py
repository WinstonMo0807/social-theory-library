"""Compare readings with a shared basis inside one currently authorized EditionReview.

The same source is one witness. Different questions about it are preserved individually.
A link summarizes the overlapping *references*, never agreement or independence.
"""
from collections import defaultdict
from ..academic_reading import digest, ensure
from .book_review import EditionReview

VERSION = "same-basis-1"
FIELDS = {"question":"问题", "statement":"释义", "scope":"范围", "kind":"类别",
          "stance":"语气", "suggested_voice":"发言者建议"}


def usable(report, status, policy, version, index):
    """Narrow an already authorized comparison further if the input context is disputed."""
    active = report["result"]["units"]
    remaining = policy["disputed"]["units"]
    ensure(status["state"]=="private_layout_trial" and status["checkpoint"]==digest(policy)
           and policy["source"]==status["source"]==report["source"]
           and policy["knowledge"]==status["knowledge"]==digest(report)
           and policy["version"]==version and policy["index"]==index
           and policy["publication"] is False and policy["academic_review"] is None
           and remaining.items()<=active.items() and not set(policy["holds"]) & remaining.keys()
           and set(policy["holds"])<=active.keys()
           and len(active)-len(remaining)==policy["counts"]["contexts"],"stale_dispute")
    return remaining.keys()


def families(view, check):
    indexed = defaultdict(list)
    seen = set()
    for uid, entry in view.entries.items():
        check()
        unit = entry["unit"]
        ensure(uid==unit["id"] and uid not in seen and
               unit["edition"]==view.book.source["edition"] and
               not unit["retrieval_eligible"] and not unit["publication_eligible"], "wrong_unit")
        seen.add(uid)
        supports, rest = [], []
        refs = set()
        for selected in entry["selected"]:
            ref, role = selected["ref"], selected["role"]
            pid = ref["id"]
            ensure(pid not in refs and (uid,role) in view.citations[pid]
                   and view.parents[pid]==selected["parent"]["id"], "unbound_role")
            refs.add(pid)
            if role=="supports":
                supports.append(pid)
            else:
                rest.append((role,pid))
        ensure(supports, "missing_support")
        indexed[tuple(sorted(supports))].append((uid,tuple(sorted(rest))))
    for basis, rows in indexed.items():
        if len(rows)<2:
            continue
        check()
        rows.sort()
        # Membership belongs to this snapshot. Adding a third reading must not move the basis.
        uid = digest([VERSION,view.book.snapshot,basis])
        members = [k for k,_ in rows]
        units = [view.entries[k]["unit"] for k in members]
        differing = [field for field in FIELDS if len({u[field] for u in units})>1]
        yield dict(id=uid,basis=list(basis),members=members,variants=len({v for _,v in rows}),
                   differing=differing,missing_scope=sum(not u["scope"].strip() for u in units),
                   meaning="unverified",publication_eligible=False,retrieval_eligible=False)


class _Comparison(EditionReview):
    """Reuse the existing card renderer and exact original/parent proof labels."""
    def __init__(self, review, members):
        self.book, self.entries, self.lines = review.book, review.entries, review.lines
        self.members = tuple(members)

    def groups(self, focus):
        ensure(focus=="shared", "wrong_view")
        yield None,self.members


def cards(review,query,check):
    for family in families(review,check):
        labels = "、".join(FIELDS[field] for field in family["differing"])
        note = "文字或标注有差异的项目为" + labels + "。" if labels else "各项表述相同。"
        head = (f'共用 {len(family["basis"])} 个依据选段。多份释义不能增加独立来源。'
                f'{note}请核对各稿是否重复、是否遗漏限定。')
        if family["variants"]>1:
            head += "其他选段或作用不同，请逐项对照。"
        comparison = _Comparison(review,family["members"])
        for card in comparison.cards("shared",query,check):
            details = "　".join(f'{i} · {review.entries[k]["unit"]["kind"]} · '
                              f'{review.entries[k]["unit"]["stance"]}' for i,k in enumerate(family["members"],1))
            yield dict(card,id=family["id"],kind=f'同一依据 · {len(family["members"])} 份待核释义',
                       text=head+"\n"+details+"\n\n"+card["text"])

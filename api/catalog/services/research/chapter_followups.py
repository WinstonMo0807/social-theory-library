"""Reopen a remote qualification through its local antecedent, never infer a relation.

Work on a single, re-authorized continuous chapter. A visible draft supplies an exact basis.
First seek an actual recurrence elsewhere, then read its following sentence in that section.
"""
from collections import defaultdict
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from . import chapter_qualifiers as cq, reading_echoes as echoes
from .book_review import ROLES

VERSION = "chapter-followups-1"
GUARDS = cq.context.transitions.GUARDS
LABELS = dict(cq.KINDS, note="注释措辞", reason="原因措辞", result="推论措辞")


@dataclass
class Review:
    dossier: cq.Dossier
    graph: ResearchLinks
    proofs: dict
    order: list

    def links(self):
        return [self.graph.nodes[k] for k in self.order if k in self.graph.nodes]


def signals(book,row,proofs):
    parent = proofs[row["original"]]
    start = row["body_start"]
    text = "".join(book.verify(parent))
    if start or row["second"]=="原文异常" or set(row["flags"]) & GUARDS:
        return
    seen = set()
    for a,b,kind,span in cq.markers(book,row,proofs):
        seen.add((kind,span["id"]))
        yield kind,span
    # Also retain explicit reasons/results and notes even without a qualification pattern.
    for a,b,kind in cq.context.offsets(text,start):
        if kind in ("note","reason","result"):
            span = cq.ct.look.narrow(book,parent,a,b)
            if (kind,span["id"]) not in seen:
                yield kind,span


def adjacent(left,right):
    return (left["run"]==right["run"] and left["ordinal"]+1==right["ordinal"]
            and left["heading"]==right["heading"] and not right["body_start"]
            and not set(left["flags"]+right["flags"]).intersection(GUARDS))


def build(book,dossier,check,*,disputed=(),withdrawn=()):
    off = set(withdrawn)
    if dossier.invalidators & off:
        return None
    rows = dossier.thread.rows
    proofs = dict(dossier.proofs)
    edges = {}
    seeds, basis, used = defaultdict(list),{},defaultdict(set)
    blocked = set(disputed)
    graph = dossier.graph
    for i,row in enumerate(rows):
        check()
        if row["second"]=="原文异常":
            blocked.add(row["original"])
        for uid,role,pid in row["uses"]:
            if uid in graph.nodes:
                used[uid].add(i)
    invalid = {u for u,indices in used.items() if any(rows[i]["original"] in blocked for i in indices)}
    for i,row in enumerate(rows):
        check()
        if row["body_start"] or row["original"] in blocked or set(row["flags"]) & GUARDS:
            continue
        for uid,role,pid in row["uses"]:
            if role!="supports" or uid not in graph.nodes or uid in invalid:
                continue
            ref = proofs[pid]
            cq.roles.interval(book,proofs[row["original"]],ref)
            text = "".join(book.verify(ref))
            basis[uid,pid] = i
            for name,a,end in cq.ct.look.forms(text,()):
                seeds[name].append(echoes.Origin(uid,dict(ref=ref),text,a,end))

    direct = {(e["proposal"],e["target_index"]) for e in dossier.links()}
    for k in range(1,len(rows)):
        check()
        j = k-1
        left,right = rows[j],rows[k]
        if (not adjacent(left,right) or left["original"] in blocked or right["original"] in blocked
                or left["body_start"]):
            continue
        follow = list(signals(book,right,proofs))
        if not follow:
            continue
        target = proofs[left["original"]]
        text = "".join(book.verify(target))
        for _,seed,b,phrase in echoes.probes(text,seeds,()):
            check()
            uid,pid = seed.uid,seed.part["ref"]["id"]
            i = basis[uid,pid]
            if (any(abs(x-j)<=2 or abs(x-k)<=2 for x in used[uid])
                    or (uid,k) in direct):
                continue
            origin = rows[i]
            one = cq.ct.look.narrow(book,proofs[pid],seed.offset,seed.offset+len(phrase))
            two = cq.ct.look.narrow(book,target,b,b+len(phrase))
            ensure("".join(book.verify(one))==phrase=="".join(book.verify(two)), "moved_word")
            if not all(echoes.rt.consecutive(ref,book) for ref in (one,two)):
                continue
            for category,marker in follow:
                for ref in (one,two,marker):
                    ensure(proofs.setdefault(ref["id"],ref)==ref, "ambiguous_source")
                refs = [pid,one["id"],two["id"],marker["id"]]
                parents = [uid]
                for r in (origin,left,right):
                    refs.extend([r["heading"],r["original"]])
                    parents.append(r["id"])
                node = cq.ct._draft("chapter_followup",refs,parents,version=VERSION,
                    edition=book.source["edition"],group=dossier.thread.group["id"],proposal=uid,
                    basis=pid,source_index=i,bridge_index=j,target_index=k,match=[one["id"],two["id"]],
                    category=category,focus=marker["id"],meaning="unverified")
                ensure(node["id"] not in edges,"duplicate_followup")
                edges[node["id"]] = node
    extra = ResearchLinks([*graph.nodes.values(),*edges.values()],proofs.keys(),withdrawn=off)
    check()
    return Review(dossier,extra,proofs,list(edges))


def cards(review,page,query,check):
    """One question per distinct proposal and distant passage, retaining all actual grounds."""
    if page is None:
        return
    proofs = page.proofs
    rows = page.dossier.thread.rows
    groups = defaultdict(list)
    for path in page.links():
        groups[path["proposal"],path["bridge_index"]].append(path)
    for (uid,j),paths in groups.items():
        check()
        entry = review.entries[uid]
        unit = entry["unit"]
        nearby,following = rows[j:j+2]
        refs,labels = {},defaultdict(list)
        def add(ref,label):
            rid = ref["id"]
            ensure(refs.setdefault(rid,ref)==ref,"repeated_id")
            if label not in labels[rid]:
                labels[rid].append(label)
        for part in entry["selected"]:
            add(part["ref"],"原稿 · "+ROLES[part["role"]])
        for path in paths:
            source = rows[path["source_index"]]
            add(proofs[source["original"]],"出发原句")
            add(proofs[path["match"][0]],"出发处原词")
            add(proofs[path["match"][1]],"再次出现的原词")
        add(proofs[nearby["original"]],"另一处的完整原句")
        add(proofs[following["original"]],"紧接其后的原句")
        for path in paths:
            add(proofs[path["focus"]],LABELS[path["category"]])
        words = list(dict.fromkeys("".join(review.book.verify(proofs[path["match"][0]])) for path in paths))
        kinds = list(dict.fromkeys(LABELS[p["category"]] for p in paths))
        offsets = sorted({p["bridge_index"]-p["source_index"] for p in paths})
        distance = "、".join(("向后" if n>0 else "向前")+str(abs(n))+"句" for n in offsets)
        location = f'区间 {nearby["run"]+1} 第 {nearby["ordinal"]+1}–{following["ordinal"]+1} 句'
        lines = [f'机器拟问　{unit["question"]}',f'待核释义　{unit["statement"]}',
                 f'原稿范围　{unit["scope"].strip() or "未写明"}',
                 f'发言者待核　机器建议为{unit["suggested_voice"]}',
                 f'{distance} · {location} · 同一写法「{"」「".join(words)}」',
                 "再读下一句的"+"、".join(kinds)+"，核对两处是否谈论同一对象、条件和说话人。",
                 "仅作补读，不自动认定学术关系。"]
        if any(r["part"] is None for r in (nearby,following)):
            lines.append("另一处尚未完成二读。")
        if query and not any(query in line for line in lines) and not any(
                query in "".join(review.book.verify(r)) for r in refs.values()):
            continue
        yield dict(id=digest([VERSION,[p["id"] for p in paths]]),kind="章内追读 · "+"、".join(kinds),
                   text="\n".join(lines),evidence=[(r,"、".join(labels[k])) for k,r in refs.items()])

"""Build private Wiki records and Mac review blocks from an authorized graph."""
from collections import Counter, defaultdict
from itertools import combinations
import re

from catalog.services.retrieval.theory_compiler import compact, identity
from catalog.services.retrieval.weknora import require
from research_tasks import link


def safe(value):
    # Store exact unescaped bytes in STL; prevent inline markup in Markdown.
    return re.sub(r'([\\\[\]<>()!#*_|\x60~])',r'\\\1'," ".join(value.split()))


def export(graph, shelf, generation, *, existing_pairs=None):
    books={b["edition"]:b for b in shelf}
    require({k:b["revision"] for k,b in books.items()}==graph.scope)
    refs,blocks,wiki,by_grade={ },[],[],defaultdict(list)
    def capture(k):
        c=graph.cards[k]
        refs[k]={t:c[t] for t in ("doc","source_revision","ref","page","offset","end","check","role",
                                    "voice","page_digest") if t in c}
        return c
    for ed,page in graph.pages.items():
        text,body,chunks=[],[],[]
        for i,a in enumerate(page["entries"],1):
            c=capture(a["ref"])
            chunks.append(c["doc"])
            line=f'{i} · {a["role"]} · {a["term"]}　{a["text"]}'
            text.append(line)
            text.append(f'发言角色待核 · {a["voice"]}')
            body += [safe(line),safe(text[-1]),f'> {safe(c["exact"])}',
                     f'[回读 PDF {c["page"]}]({link(c["ref"])})']
            for term in set([a["term"],*c["terms"]]):
                by_grade[term].append((ed,c["id"]))
        text.append("待核问题　"+page["check"])
        body.append(safe(text[-1]))
        title=f'《{books[ed]["title"]}》{page["title"]}'
        blocks.append(dict(id=page["id"],title=title,text="\n".join(text),refs=page["dependencies"],
                           kind="Wiki · 机器归纳 · 依次核对下列两处原文",state="machine_draft",
                           depends=[],questions=[page["check"]],version=page["version"]))
        wiki.append(dict(id=ed,slug="stl-"+ed,title=title,version=1,page_type="synthesis",status="draft",
                         content="\n\n".join(body),summary=page["check"],source_refs=[ed],
                         chunk_refs=chunks,page_metadata=dict(origin="stl_draft",page=page,
                         source_namespace="stl-discovery",bindings={k:refs[k] for k in page["dependencies"]})))
    # Compare witnessed spellings in different works. This does not assert identity,
    # response, or influence. Show both citations; drop if either page is withheld.
    seen,uses=set(),Counter()
    for t,values in sorted(by_grade.items(),key=lambda x:(-len(x[0]),len(x[1]),x[0])):
        if len(values)>12:
            continue
        for (l,a),(r,b) in combinations(sorted(values),2):
            if books[l]["work"]==books[r]["work"] or (l,r) in seen or max(uses[l],uses[r])>=3:
                continue
            if len(blocks)>=128:
                break
            if existing_pairs is not None and identity([t,a,b]) not in existing_pairs:
                continue
            seen.add((l,r))
            uses.update([l,r])
            require(t in compact(capture(a)["exact"]) and t in compact(capture(b)["exact"]))
            blocks.append(dict(id=identity([t,a,b]),title=f'“{t}”在两处指的是同一件事吗？',
                         text=f'《{books[l]["title"]}》 ↔ 《{books[r]["title"]}》\n逐处核对发言者、分析单位、适用条件和反例。',
                         kind="图谱 · 同形词对读 · 词形相同不能证明概念相同或存在承继",
                         state="machine_draft",refs=[a,b],depends=[graph.pages[e]["id"] for e in (l,r)],questions=[t]))
    return dict(schema="stl.research-desk.v1",state="machine_draft",shelf=shelf,generation=str(generation),
                refs=refs,blocks=blocks,withdrawn=[],key=identity(blocks)),wiki

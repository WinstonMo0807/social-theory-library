"""A separate, source-only search for unlisted wording next to a scholarly cue.

Reuse the page guide in each of the two selected editions. The shelf-wide comparison does
not require this cost on every search. No learned alias, expansion, or new primary index.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
from itertools import islice

from ..academic_reading import digest,ensure
from ..retrieval import argument_roles, chapter_lookups as look
from . import reading_terms as rt

VERSION = "reading-echoes-3"


@dataclass(frozen=True)
class Origin:
    uid: str
    part: dict
    text: str
    offset: int
    limit: int


class Edition(rt.Quoted):
    def __init__(self,edition):
        self.book,self.view,self.index = edition.book,edition.view,edition.index
        self.parents,self.uses,self.guide = edition.parents,edition.uses,edition.guide
        self.intervals = edition.intervals


def compile_origins(edition,check):
    """Only use selected source characters, never generated words or surrounding text."""
    words = defaultdict(list)
    for uid,part in edition.uses:
        check()
        text = edition.text(part["ref"])
        for name,a,end in look.forms(text,()):
            words[name].append(Origin(uid,part,text,a,end))
    return words


def probes(text,words,known):
    """Extend each exact overlap, once per distinct selected clause and target line."""
    best = {}
    for name,b,stop in look.forms(text,()):
        for row in words.get(name,()):
            size = len(name)
            a = row.offset
            while a+size<row.limit and b+size<stop and row.text[a+size]==text[b+size]:
                size += 1
            phrase = text[b:b+size]
            if phrase in known or not look.literal.terms(phrase).keys()-look.literal.FILLER:
                continue
            pos = row.uid,row.part["ref"]["id"]
            rank = size,-b,-a
            if pos not in best or rank>best[pos][0]:
                best[pos] = rank,row,b,phrase
    return best.values()


def candidates(source,target,query,check):
    """Recompute the exact cue inside the same clause, without borrowing a neighbouring marker."""
    from ..retrieval import scholarly_context as ctx
    words = compile_origins(source,check)
    if not words:
        return
    known = {rt.spelling_key(e["term"]) for e in target.index.entries.values()}
    groups = defaultdict(list)
    for n,_,_,rows in target.guide["pages"]:
        check()
        page = target.book.pages[n-1]
        for row in rows:
            start,end,marks,_ = row
            if not marks or not target.intervals.open_range(n,start,end):
                continue
            text = page.text[start:end]
            for _,origin,b,phrase in probes(text,words,known):
                if query and query not in text and query not in origin.text:
                    continue
                check()
                ctx.verify_row(page.text,row,target.index.entries)
                a = origin.offset
                first = look.narrow(source.book,origin.part["ref"],a,a+len(phrase))
                if not rt.consecutive(first,source.book):
                    continue
                second = target.book.evidence([(n,start+b,start+b+len(phrase))])
                line = target.book.evidence([(n,start,end)])
                cues = argument_roles.nearby(target.book,line,second)
                if not cues:
                    continue
                kind = next(k for k in rt.PRIORITY if k in cues)
                # A second occurrence of the same cue cannot substitute for the actual trigger.
                if not any(ctx.ROLES[t]==kind and target.book.evidence([(n,x,y)])==cues[kind]
                           for t,x,y in marks):
                    continue
                seed = rt.Seed(origin.uid,origin.part,first)
                groups[origin.uid].append((kind,seed,second,line,cues[kind],phrase))
    def rank(row):
        kind,_,_,_,_,phrase = row
        return (-len(phrase),rt.PRIORITY.index(kind))
    pending = deque(iter(sorted(rows,key=rank)) for rows in groups.values())
    while pending:
        check()
        strand = pending.popleft()
        row = next(strand,None)
        if row:
            yield row
            pending.append(strand)


def compare(left,right,query,check):
    from itertools import zip_longest
    sides = rt.directions(Edition(left),Edition(right))
    streams = [candidates(a,b,query,check) for a,b in sides]
    for pair in zip_longest(*streams):
        for (src,dst),row in zip(sides,pair,strict=True):
            if row:
                yield (src,dst,*row)


def bind(source,target,kind,seed,second,line,signal,phrase,*,withdrawn=()):
    ensure(phrase==source.text(seed.hit)==target.text(second) and
           argument_roles.nearby(target.book,line,second).get(kind)==signal,"different_cue")
    path = rt.bind(source,target,("exact",digest(phrase)),seed,second,withdrawn=withdrawn,excerpt=line)
    if not path:
        return None
    graph,common,points = path
    item = dict(state="machine_candidate",kind="comparison_cue",protocol=VERSION,parents=[common["id"]],
                refs=[line["id"],signal["id"],target.index.fingerprint],cue=kind,meaning="unverified",
                publication_eligible=False,retrieval_eligible=False,speaker_verified=False)
    item = dict(item,id=digest(item))
    records = list(graph.nodes.values())+[item]
    links = rt.ResearchLinks(records,{ref for r in records for ref in r["refs"]},withdrawn=withdrawn)
    return (links,item,points) if item["id"] in links.nodes else None


def bundles(matches,check,*,size=4):
    """Use a target passage once per small review group; do not equate different readings."""
    ensure(type(size) is int and 1<=size<=4,"batch_size")
    groups = defaultdict(list)
    for row in matches:
        check()
        source,target,kind,seed,word,line,signal,phrase = row
        groups[line["id"]].append(row)
    # Give each passage a turn before emitting more of its associated interpretations.
    tails = deque(iter(rows) for rows in groups.values())
    while tails:
        check()
        group = tails.popleft()
        part = tuple(islice(group,size))
        if part:
            yield part
        if len(part)==size:
            tails.append(group)


def filters(query):
    tag,_,rest = query.partition(" ")
    if tag in ("#四字","#较长"):
        return tag,rest.lstrip()
    return "",query


def selected(rows,tag):
    ensure(tag in ("","#四字","#较长"),"invalid_filter")
    for row in rows:
        if not tag or (len(row[-1])==4)==(tag=="#四字"):
            yield row


def joint_card(rows,titles):
    ensure(1<=len(rows)<=4,"batch_size")
    home,other,_,_,_,line,_,_ = rows[0]
    a,b = home.book.source,other.book.source
    target = line["id"]
    heading = "同一作品的两个版本" if a["work"]==b["work"] else "跨书对读"
    points,labels = {},defaultdict(list)
    messages,links = [],[]
    def add(book,ref,label):
        pid = ref["id"]
        ensure(points.setdefault(pid,(book,ref))==(book,ref),"source_collision")
        if label not in labels[pid]:
            labels[pid].append(label)
    add(other.book,line,"乙 · 对读原句")
    for i,row in enumerate(rows,1):
        source,dst,kind,seed,word,original,signal,phrase = row
        ensure(source is home and dst is other and original==line,"different_target")
        _,node,_ = bind(*row)
        ensure(node["id"] not in links,"repeated_link")
        links.append(node["id"])
        e = source.view.entries[seed.unit]
        u = e["unit"]
        cue = dst.text(signal)
        length = "四字重合" if len(phrase)==4 else f"重合 {len(phrase)} 字符"
        messages.append(f'〔{i}〕“{phrase}” · {length} · 甲稿拟作{rt.ROLES[seed.part["role"]]}\n'
                        f'乙书同一分句有“{cue}”（{rt.SIGNALS[kind]}措辞）\n'
                        f'出发稿拟问　{u["question"]}\n待核释义　{u["statement"]}\n'
                        f'范围　{u["scope"].strip() or "原稿未写明"}')
        add(dst.book,word,f"乙〔{i}〕重合处")
        add(dst.book,signal,f"乙〔{i}〕提示词")
        add(source.book,seed.part["parent"],f"甲〔{i}〕所在原句")
        add(source.book,seed.hit,f"甲〔{i}〕重合处")
        for part in e["selected"]:
            add(source.book,part["ref"],f'甲〔{i}〕'+rt.ROLES[part["role"]])
    if all(len(row[-1])==4 for row in rows):
        heading += " · 仅四字重合"
    info = "下列线索共用乙书一处原文。字串和标点位置相符，词义、发言者及学术关系仍待核。"
    return dict(id=digest([VERSION,target,links]),title=f'甲《{titles[a["work"]]}》　乙《{titles[b["work"]]}》',
                kind=f'{heading} · 补查 · {len(rows)} 条线索',text="\n\n".join([info,*messages]),
                evidence=[(book,ref,"、".join(labels[pid])) for pid,(book,ref) in points.items()])

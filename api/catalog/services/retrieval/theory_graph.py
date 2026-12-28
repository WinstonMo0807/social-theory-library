"""Scoped, disposable research graph. Only original passages can leave as leads."""
from collections import Counter, defaultdict
from math import log
import re
from unicodedata import normalize

from .compiled_evidence import identity, terms
from .theory_compiler import GENERIC, ROLES, VOICES, VERSION, compact
from .weknora import require

FILLER = GENERIC | set("什么 如何 怎样 为什么 为何 哪些 指出 说明 原话 原文 作者 论述 观点 依据 理论 具体 哪种 分析 论证 判断 认为 描述 何种 提出 区分 关于 根据 界定 其中 试图 适用 他的 能否 表达 理解 这一 一个 通过 之间 出现 揭示 概括 反驳".split())


def canonical(s):
    return re.sub(r"[\W_]+", "", normalize("NFKC", s).casefold())


def aliases(authors):
    for a in authors:
        for name in (a["name"], a.get("original")):
            if not name:
                continue
            yield canonical(name)
            part = re.split(r"[·•\s]+", name)[-1]
            if len(part)>=2:
                yield canonical(part)


class TheoryGraph:
    """Every instantiation is bound to a permission snapshot, including the IDF."""
    def __init__(self, packets, pages, authorized, withdrawn=()):
        from catalog.services.knowledge_sources import digest
        self.scope = dict(authorized)
        self.nodes, self.edges, self.cards, self.books, self.pages = {}, [], {}, {}, {}
        self.terms, self.wiki, self.lookup = defaultdict(set), {}, defaultdict(set)
        held = set(withdrawn)
        by_book = {p["edition"]:p for p in pages}
        require(len(by_book)==len(pages))
        for packet in packets:
            item = packet["edition"]
            ed = item["edition"]
            if ed in held or authorized.get(ed)!=item["revision"]:
                continue
            require(ed not in self.books and packet["policy"]==VERSION)
            self.books[ed] = (item, set(aliases(packet["authors"])))
            book = self.node("edition", ed, item["title"])
            work = self.node("work", item["work"])
            self.edge(work, book, "has_edition", [], "catalogue")
            for author in packet["authors"]:
                require(author["role"] in {"author","chief_editor"})
                person = self.node("person", author["id"], author["name"])
                self.edge(person, book, author["role"], [], "catalogue")
            for c in packet["cards"]:
                k, ref = c["id"], c["ref"]
                if k in held:
                    continue
                require(k not in self.cards and ref["edition"]==ed and ref["asset"]==item["asset"]
                        and ref["revision"]==item["rev"] and c["source_revision"]==item["revision"]
                        and c["end"]-c["offset"]==len(c["exact"]) and digest(c["exact"])==c["check"]
                        and k==identity([item["rev"],c["page"],c["offset"],c["end"],c["check"]]))
                self.cards[k]=c
                evidence = self.node("evidence", k, str(c["page"]))
                self.edge(book, evidence, "contains", [k], "located")
                value = compact(c["exact"])
                for t in c["terms"]:
                    require(t in value and t not in GENERIC)
                    self.term(t, evidence, k)
                for t in terms(value)-FILLER:
                    self.lookup[t].add(k)
            page = by_book.get(ed)
            if not page:
                continue
            require(page["version"]==identity({k:v for k,v in page.items() if k!="version"})
                    and page["source"]==identity(packet) and page["policy"]==VERSION
                    and page["revision"]==item["revision"] and page["state"]=="machine_draft"
                    and page["dependencies"]==[a["ref"] for a in page["entries"]]
                    and len(set(page["dependencies"]))==len(page["entries"])==2)
            parents = {page["id"],page["version"],*[a["id"] for a in page["entries"]],*page["dependencies"]}
            if parents & held:
                continue
            self.pages[ed] = page
            wiki = self.node("wiki", page["id"], page["title"])
            self.edge(wiki, book, "reads_edition", page["dependencies"])
            for a in page["entries"]:
                k = a["ref"]
                c = self.cards[k]
                require(c["ref"]["edition"]==ed and a["state"]=="machine_draft"
                        and a["attribution"]=="unreviewed" and a["role"] in ROLES and a["voice"] in VOICES
                        and a["term"] and a["term"] in compact(c["exact"]))
                claim = self.node("claim", a["id"], a["text"])
                self.edge(wiki, claim, "proposes", [k])
                self.edge(claim, "evidence:"+k, "based_on", [k], role=a["role"], voice=a["voice"])
                self.edge(claim, self.term(a["term"],"evidence:"+k,k), "discusses", [k])
                self.wiki[k] = terms(page["title"]+" "+a["text"]+" "+a["term"])-FILLER
        for k,c in self.cards.items():
            for mention in re.findall(r"《([^《》]{2,48})》",compact(c["exact"])):
                matches = {v["work"] for ed,(v,_) in self.books.items()
                           if ed!=c["ref"]["edition"] and canonical(v["title"])==canonical(mention)}
                if len(matches)==1:
                    self.edge("evidence:"+k,"work:"+next(iter(matches)),"title_mention",[k])

    def node(self, kind, key, label=""):
        key = kind+":"+str(key)
        self.nodes[key] = label
        return key

    def edge(self, start, end, relation, refs, status="machine_draft", **detail):
        require(start in self.nodes and end in self.nodes and set(refs)<=self.cards.keys())
        self.edges.append(dict(src=start,dst=end,relation=relation,state=status,refs=refs,**detail))

    def term(self, term, evidence, key):
        # Spellings are not concepts, and paths never imply historical influence.
        node = self.node("spelling", term, term)
        if key not in self.terms[term]:
            self.edge(evidence,node,"contains_spelling",[key],"located")
            self.terms[term].add(key)
        return node

    def export(self):
        return dict(nodes=self.nodes,edges=self.edges,scope=self.scope,policy=VERSION)

    def candidates(self, query, allowed, *, limit=8):
        """Rank a bounded subgraph in memory. Revalidate live proof bytes before admission."""
        from .knowledge_graph import _ppr
        require(dict(allowed)==self.scope and 0<limit<=8)
        q, tokens = canonical(query), terms(query)-FILLER
        title, names = set(), set()
        for ed,(item, authors) in self.books.items():
            t=canonical(item["title"])
            if len(t)>=3 and t in q:
                title.add(ed)
            if any(len(a)>=2 and a in q for a in authors):
                names.add(ed)
        base, boost = Counter(), Counter()
        active = set()
        for t in sorted(tokens):
            keys = self.lookup.get(t,())
            if keys:
                weight = log((len(self.cards)+1)/(len(keys)+1))
                for k in sorted(keys):
                    base[k]+=weight
        for t,keys in self.terms.items():
            if t in q and t not in FILLER:
                active.add(t)
                for k in sorted(keys):
                    base[k]+=min(10,len(t)*1.6)
        for k,text in self.wiki.items():
            count = len(text & tokens)
            if count>=2:
                boost[k]+=min(16,count*3)
        seeds = {}
        for k in sorted(set(base)|set(boost)):
            ed=self.cards[k]["ref"]["edition"]
            if base[k]+boost[k]<4:
                continue
            seeds[k]=base[k]+boost[k]+(28 if ed in title else 14 if ed in names else 0)
        ordered = sorted(seeds,key=lambda k:-seeds[k])[:96]
        if not ordered:
            return []
        adjacency = defaultdict(set)
        def connect(a,b):
            adjacency[a].add(b)
            adjacency[b].add(a)
        restart={}
        for k in ordered:
            node="evidence:"+k
            c=self.cards[k]
            restart[node]=seeds[k]
            connect(node,"edition:"+c["ref"]["edition"])
            for t in c["terms"]:
                if t in active or 2<=len(self.terms[t])<=24:
                    connect(node,"spelling:"+t)
        for ed,p in self.pages.items():
            for a in p["entries"]:
                k=a["ref"]
                if k in seeds and "evidence:"+k in restart:
                    node="claim:"+a["id"]
                    connect(node,"wiki:"+p["id"])
                    connect(node,"evidence:"+k)
                    connect(node,"spelling:"+a["term"])
                    if k in boost:
                        restart[node]=boost[k]
        scores,_=_ppr({k:sorted(v) for k,v in sorted(adjacency.items())},restart,damping=.65)
        mass=max(scores["evidence:"+k] for k in ordered)
        peak=seeds[ordered[0]]
        def value(k):
            return .72*seeds[k]/peak+.28*scores["evidence:"+k]/mass
        leads, seen, counts=[],set(),Counter()
        for k in sorted(ordered,key=lambda k:-value(k)):
            card=self.cards[k]
            ed=card["ref"]["edition"]
            if counts[ed]>=4 or card["doc"] in seen:
                continue
            counts[ed]+=1
            seen.add(card["doc"])
            leads.append(dict(key=k,doc=card["doc"],wiki=k in boost,authority=ed in title|names,
                              projected=round(value(k),6),before_walk=ordered.index(k)+1))
            if len(leads)==limit:
                break
        return leads

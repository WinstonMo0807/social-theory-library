"""Read other pages of this exact edition from a draft's verified source spelling.

Use the existing lexical postings even on pages with no machine reading. A cue is a reason
to inspect a passage, not an assigned rhetorical role or an endorsed interpretation.
"""
from collections import defaultdict, deque

from ..academic_reading import digest, ensure
from ..retrieval import argument_roles
from . import reading_terms as terms

VERSION = "book-revisit-2"
GROUPING = "by-printed-row-2"


class Revisit:
    def __init__(self, source, records, disputed, check):
        self.source = source
        self.book = source.book
        # A later reading may add new target boundaries even when the source draft is unchanged.
        local = {r["id"] for rec in records for r in rec["context"]}
        intervals = terms.Intervals(self.book,records,(source.intervals.held & local) | set(disputed),check)
        self.sentences,self.excluded = intervals.sentences,intervals.excluded
        self.input_pages = {}
        found = intervals.held
        for uid,record in source.parents.items():
            if not any(r["id"] in found for r in record["context"]):
                self.input_pages[uid] = {s["page_number"] for r in record["context"] for s in r["segments"]}

    def _target(self, hit):
        a,b,marks,_ = hit.row
        # A different posting on this row may span the cut. Keep the selected
        # word and its printed context inside the original row.
        if not marks or hit.right>b or any(a<end and start<b for start,end in self.excluded.get(hit.page,())):
            return None
        word,line = self.source.verify(hit)
        if line["segments"][0]["end"]!=b:
            line = self.book.evidence([(hit.page,a,b)])
        # verify() reconstructs the first mark per role in the whole row.
        # nearby() re-reads just the selected clause. The same role may be
        # printed twice, in which case only the local occurrence is evidence.
        roles = {terms.ctx.ROLES[k] for k,_,_ in marks}
        nearby = argument_roles.nearby(self.book,line,word)
        cues = {role:nearby[role] for role in terms.PRIORITY if role in roles and role in nearby}
        return (word,line,cues) if cues else None

    def candidates(self, query, check):
        """Interleave seeds without storing a product of quotations and pages."""
        source = self.source
        queue = deque()
        for group in sorted(source.seeds):
            check()
            if group[0]!="object" or group[1]=="work":
                continue
            seeds = [s for s in source.seeds[group] if s.unit in self.input_pages
                     and s.part["role"]=="supports"]
            if not seeds:
                continue
            by_role = defaultdict(list)
            for hit in source.mentions[group]:
                check()
                target = self._target(hit)
                if target:
                    _,_,cues = target
                    by_role[next(iter(cues))].append(hit)
            hits = [hit for role in terms.PRIORITY for hit in by_role.get(role,())]
            if hits:
                for seed in seeds:
                    selected = not query or query in "".join(self.book.verify(seed.part["ref"]))
                    queue.append((group,seed,iter(hits),selected))
        while queue:
            check()
            group,seed,pending,selected = queue.popleft()
            for hit in pending:
                check()
                if hit.page in self.input_pages[seed.unit]:
                    continue
                if not selected and query not in self.book.pages[hit.page-1].text[hit.row[0]:hit.row[1]]:
                    continue
                yield group,seed,hit
                queue.append((group,seed,pending,selected))
                break

    def bind(self, group, seed, hit, *, withdrawn=()):
        source = self.source
        ensure(group[0]=="object" and group[1]!="work" and seed in source.seeds.get(group,())
               and hit in source.mentions.get(group,()) and seed.part["role"]=="supports"
               and seed.unit in self.input_pages and hit.page not in self.input_pages[seed.unit],
               "outside_revisit")
        left,_ = source.verify(seed.hit)
        target = self._target(hit)
        ensure(target and terms.contains(seed.part["ref"],left),"unbound_revisit")
        right,line,cues = target
        src = terms.reading_node(source,seed)
        refs = [seed.part["ref"]["id"],left["id"],right["id"],line["id"],
                source.index.fingerprint,*(r["id"] for r in cues.values())]
        refs.extend(s["page_id"] for ref in [line,*source.parents[seed.unit]["context"]]
                    for s in ref["segments"])
        # Page-guide rows may cut across the original sequential reader's boundaries.
        # A withdrawal by original sentence ID must invalidate even a partial overlap.
        for start,end,ref in self.sentences.get(hit.page,()):
            if start<hit.row[1] and hit.row[0]<end:
                self.book.verify(ref)
                refs.append(ref["id"])
        node = dict(kind="book_revisit",protocol=VERSION,state="machine_candidate",
                    edition=self.book.source["edition"],parents=[src["id"]],refs=list(dict.fromkeys(refs)),
                    subject=seed.unit,target=line["id"],group=group,signals=list(cues),
                    approval="unreviewed",meaning="unverified",speaker_verified=False,
                    publication_eligible=False,retrieval_eligible=False)
        node = dict(node,id=digest(node))
        graph = terms.ResearchLinks([src,node],set(src["refs"]) | set(node["refs"]),withdrawn=withdrawn)
        return (graph,node,left,right,line,cues) if node["id"] in graph.nodes else None

    def cards(self, query, check, *, skip=0, take=None):
        """Page by printed position, keeping every distinct reading and path in that position.

        A second seed can arrive after many other positions. Collect the requested positions
        to exhaustion, but do not store or hydrate the path product for the rest of the book.
        """
        ensure(skip>=0 and (take is None or take>0),"invalid_revisit_page")
        tag, _, literal = query.partition(" ")
        if tag == "#异页原话":
            from . import wording_inventory
            yield from wording_inventory.cards(self, literal.strip(), check, skip=skip, take=take)
            return
        seen,groups = set(),{}
        for group,seed,hit in self.candidates(query,check):
            key = (hit.page,hit.row[0],hit.row[1])
            if key not in seen:
                if len(seen)>=skip and (take is None or len(groups)<take):
                    groups[key] = []
                seen.add(key)
            if key in groups:
                groups[key].append((group,seed,hit))
        for paths in groups.values():
            yield self._card(paths,check)

    def _card(self, paths, check):
        origins,seen = {},set()
        target = None
        for group,seed,hit in paths:
            check()
            _,node,left,right,line,cues = self.bind(group,seed,hit)
            ensure((target is None or target==line) and node["id"] not in seen,"wrong_revisit_group")
            target = line
            seen.add(node["id"])
            entry = self.source.view.entries[seed.unit]
            if seed.unit not in origins:
                unit = entry["unit"]
                origins[seed.unit] = dict(id=seed.unit,question=unit["question"],
                    statement=unit["statement"],scope=unit["scope"].strip() or "未写明",paths=[])
            first,second = self.source.text(seed.hit),self.source.text(hit)
            match = "同一写法" if terms.spelling_key(first)==terms.spelling_key(second) else "词表异名"
            labels = "、".join(terms.SIGNALS[c] for c in cues)
            evidence = [(seed.part["ref"],"出发稿 · 直接依据"),(seed.part["parent"],"依据所在原句"),
                        (left,"出发词语"),(right,"另一处词语")]
            evidence.extend((ref,terms.SIGNALS[k]+"措辞") for k,ref in cues.items())
            evidence.extend((p["ref"],"同稿其他选段 · "+terms.ROLES[p["role"]])
                            for p in entry["selected"] if p["ref"]!=seed.part["ref"])
            origins[seed.unit]["paths"].append(dict(id=node["id"],evidence=evidence,
                label=f'第 {seed.hit.page} 页「{first}」与第 {hit.page} 页「{second}」 · {match} · {labels}'))
        return dict(id=target["id"],kind=f"书内跨页追读 · {len(origins)} 份待核稿 · {len(seen)} 条线索",
                    text="请分别核对词义、说话人及适用条件，不据此认定两段论证相关。",
                    evidence=[(target,"同版另一页 · 待核原文")],origins=list(origins.values()))

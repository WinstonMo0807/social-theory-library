"""Scoped private reading blocks and their revocable search projections.

The caller loads an already authorized, fingerprinted ReadingGuide. A catalogue
or reader-scope change requires a new guide. Do not store or publish this view.
"""
from collections import defaultdict
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from .reading_routes import source_ids
from .route_search import ReadingGuide, VERSION


@dataclass(frozen=True)
class Change:
    pages: frozenset
    blocks: frozenset
    routes: frozenset


@dataclass(frozen=True)
class EvidencePage:
    unit: str
    originals: tuple
    comparisons: tuple
    version: str
    state: str = "machine_draft"
    publication_eligible: bool = False
    retrieval_eligible: bool = False


class ReadingDependencies:
    """Reuse the academic dependency graph, keeping window lifetime out of citations."""

    def __init__(self, guide, check):
        self.guide = guide
        self.originals = defaultdict(set)
        self.edges = defaultdict(dict)
        self.routes = defaultdict(list)
        self.route_keys = {}
        self.by_unit = defaultdict(set)
        self.endpoints = {}
        records = []
        proofs = set()
        dependencies = defaultdict(set)
        paths = []
        for pid, refs in guide.paths.items():
            for path in refs:
                uid, src, edge = path["unit"], path["origin"], path["edge"]
                ensure(path["end"]==pid and src in guide.positions and uid, "missing_origin")
                if not edge:
                    ensure(src==pid and uid in path["deps"], "unbound_note")
                    self.originals[uid].add(src)
                    dependencies[uid].update(path["deps"])
                    dependencies[uid].update(source_ids(guide.positions[src]["proof"]))
                paths.append(path)

        def node(key, kind, unit, refs, parents):
            refs=set(refs)-{key}
            ensure(refs and all(refs), "empty_dependencies")
            proofs.update(refs)
            records.append(dict(id=key, kind=kind, unit=unit, refs=sorted(refs), parents=parents,
                                state="machine_draft", publication_eligible=False,
                                retrieval_eligible=False))

        for uid, refs in dependencies.items():
            node(uid, "wiki_block", uid, refs, [])
        for n,path in enumerate(paths):
            if n%128==0:
                check()
            uid, src, dst, edge = (path[k] for k in ("unit","origin","end","edge"))
            ensure(src in self.originals[uid], "wrong_interpretation")
            if edge:
                ensure(edge in path["deps"] and edge not in self.edges[uid], "unbound_link")
                node(edge,"reading_comparison",uid,set(path["deps"])|
                     source_ids(guide.positions[dst]["proof"]),[uid])
                self.edges[uid][edge]=(src,dst)
            windows={guide.generation}
            for pid in (src,dst):
                for doc in guide.positions[pid]["windows"]:
                    windows.update((doc,guide.documents[doc]["anchor"]))
            rid=digest(["reading-side-1",guide.generation,uid,src,dst,edge])
            node(rid,"reading_route",uid,windows,[edge or uid])
            self.routes[(src,dst,edge)].append(rid)
            self.route_keys[uid,src,dst,edge]=rid
            self.by_unit[uid].add(rid)
            self.endpoints[rid]=(src,dst)
        self.graph=ResearchLinks(records,proofs)
        ensure(len(records)==len(self.graph.nodes),"incomplete_paths")
        check()

    def impact(self, identifiers):
        keys=set(identifiers)
        affected=self.graph.affected(keys) | (keys & self.graph.nodes.keys())
        routes=affected & self.endpoints.keys()
        blocks=affected-routes
        return Change(frozenset(self.graph.nodes[b]["unit"] for b in blocks),
                      frozenset(blocks),frozenset(routes))

    def page(self, uid, blocked):
        ensure(uid in self.originals, "unavailable")
        if uid in blocked:
            return None
        refs=tuple(sorted(self.originals[uid]))
        comparisons=tuple(sorted((edge,*ends) for edge,ends in self.edges[uid].items()
                                 if edge not in blocked))
        return EvidencePage(uid,refs,comparisons,digest(["evidence-page-1",uid,refs,comparisons]))


class CurrentReadings:
    """Single-writer, fail-closed snapshot. Caller checks the current authority on each read.

    read_state() supplies an opaque revision and ALL current holds. Rebuilds
    revalidate exact sources before opening a page. The queue can be rebuilt
    from that authority after a process exit; no human page is overwritten.
    """

    def __init__(self, index, read_state):
        self.index=index
        self.read_state=read_state
        self.state=None
        self.pages={}
        self.pending=set(index.originals)
        self._available=None
        self.blocked=Change(frozenset(),frozenset(),frozenset())
        self.sync()

    def sync(self):
        version, withheld=self.read_state()
        state=(version,frozenset(withheld))
        ensure(version and all(state[1]), "missing_state")
        if self.state==state:
            return state
        ensure(self.state is None or self.state[0]!=version, "conflicting_revision")
        new=self.index.impact(state[1])
        changed=self.blocked.blocks^new.blocks
        touched={self.index.graph.nodes[k]["unit"] for k in changed}
        for uid in touched:
            self.pages.pop(uid,None)
        self.pending.update(touched)
        self._available=None
        self.blocked=new
        self.state=state
        return state

    def refresh(self, verify, check, *, limit):
        ensure(type(limit) is int and limit>0, "invalid_batch")
        before=self.sync()
        done=[]
        for uid in sorted(self.pending)[:limit]:
            check()
            ensure(self.sync()==before, "changed_before_read")
            page=self.index.page(uid,self.blocked.blocks)
            if page is not None:
                ensure(verify(page) is True, "unverified")
            check()
            ensure(self.sync()==before, "changed_during_read")
            if page is not None:
                self.pages[uid]=page
            self.pending.remove(uid)
            self._available=None
            done.append(uid)
        return tuple(done)

    def get(self, uid):
        self.sync()
        return self.pages.get(uid)

    def allows(self, offer):
        self.sync()
        key=(offer.via,offer.excerpt,offer.link)
        if offer.excerpt not in self.index.guide.positions:
            return False
        target=self.index.guide.positions[offer.excerpt]
        if offer.document!=target["windows"][0] or offer.split!=(offer.document not in target["whole"]):
            return False
        for rid in self.index.routes.get(key,()):
            unit=self.index.graph.nodes[rid]["unit"]
            if rid not in self.blocked.routes and unit in self.pages:
                return True
        return False

    def available(self, check):
        """Assemble before scoring. Hidden terms may not change frequencies or crowd out live pages."""
        state = self.sync()
        if self._available is not None:
            return self._available
        guide = self.index.guide
        disabled = self.pending | self.blocked.blocks
        if not disabled and not self.blocked.routes:
            return guide

        def volumes(scope):
            by_ed = {ed:dict(edition=ed, revision=stamp, version=VERSION,
                             generation=guide.generation, positions={}, documents={}, paths=[])
                     for ed,stamp in scope.items()}
            for n,(pid,p) in enumerate(guide.positions.items()):
                if n%128==0:
                    check()
                row = by_ed[p["proof"]["edition"]]
                row["positions"][pid]=p
                row["documents"].update((k,guide.documents[k]) for k in p["windows"])
                for path in guide.paths[pid]:
                    rid=self.index.route_keys[path["unit"],path["origin"],pid,path["edge"]]
                    if path["unit"] not in disabled and rid not in self.blocked.routes:
                        row["paths"].append(path)
            return by_ed.values()

        result=ReadingGuide(volumes,guide.scope,guide.generation,check,withdrawn=state[1])
        ensure(self.sync()==state, "changed_during_selection")
        self._available=result
        return result

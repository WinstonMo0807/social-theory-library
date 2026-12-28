"""On-demand, staff-only backlinks from already verified search results.

Keep the original ranking. No note prose, predicted speaker or comparison is
a reason to attach another source. Return all roles in their separate drafts.
"""
from collections import defaultdict
from copy import deepcopy

from ..academic_reading import ensure
from ..retrieval import route_documents
from ..retrieval.ordered_compilation import FUNCTIONS
from ..retrieval.parallel_reading import additional, included


class ResultReadings:
    """Request-local index over a restricted BookCandidates view and its own BookKnowledge."""

    def __init__(self, user, generation, view, knowledge, check):
        self.user, self.generation, self.view = user, generation, view
        self.check = check
        self.authority = self._scope()
        ensure(view.readings is knowledge.task.readings, "different_readings")
        self.by_window = defaultdict(set)
        self.by_excerpt = defaultdict(set)
        self.groups = {}
        eligible = defaultdict(set)
        for i,(pid,paths) in enumerate(view.paths.items()):
            if i % 128 == 0:
                check()
            for path in paths:
                if not path["edge"]:
                    ensure(pid==path["origin"]==path["end"], "wrong_endpoint")
                    eligible[path["unit"]].add(pid)
        for i,(uid,pids) in enumerate(eligible.items()):
            if i % 128 == 0:
                check()
            page = view.readings.get(uid)
            ensure(page is not None and page.state=="machine_draft" and
                   not page.publication_eligible and not page.retrieval_eligible, "unavailable_draft")
            # A withheld excerpt must not leave a claim stripped of its limits.
            if pids != set(page.originals):
                continue
            link = knowledge.links[uid]
            ensure(len(link.evidence)==len(pids) and {p for p,_ in link.evidence}==pids,
                   "changed_evidence")
            self.groups[uid] = (page.version,link)
            for pid,role in link.evidence:
                position = view.positions[pid]
                ensure(role in FUNCTIONS.values() and link.edition==position["proof"]["edition"]
                       and set(position["whole"])<=set(position["windows"]), "wrong_source")
                self.by_excerpt[pid].add(uid)
                for doc in position["whole"]:
                    self.by_window[doc].add(uid)
        ensure(self._scope()==self.authority, "changed_access")

    def _scope(self):
        self.check()
        return route_documents.expected_scope(self.user,self.view,self.generation)

    def _primary(self, hits):
        """hits maps at most 20 ordered document IDs to the caller's revalidated addresses."""
        ensure(self._scope()==self.authority, "changed_access")
        view = self.view
        ensure(isinstance(hits,dict) and len(hits)<=20 and all(
            loc["edition"] in view.scope and loc["segments"] and
            (doc not in view.documents or loc==view.documents[doc]) for doc,loc in hits.items()),
            "wrong_hits")
        return dict.fromkeys(uid for doc in hits for uid in sorted(self.by_window.get(doc,())))

    def resolve(self, hits):
        return self._material(hits, self._primary(hits))

    def companion(self, hits, query, *, limit=8):
        """Optional additional reading. Never insert a suggestion into the main results.

        Use the restricted index of original words only. A comparison does not
        establish authorship. Keep each suggested passage's other evidence in
        the same draft, including limits which contain no query words.
        """
        from ..academic_wiki import page_link
        primary = self._primary(hits)
        ensure(type(limit) is int and 0 <= limit <= 8, "invalid_limit")
        view = self.view
        offers = view.suggest(query, view.scope, view.generation, limit=limit)
        selected, seeds = {}, []
        for offer in additional(view, offers, hits.values()):
            pid = offer.excerpt
            if offer.link is not None or offer.via != pid:
                continue
            units = self.by_excerpt.get(pid, set()) - primary.keys()
            if units:
                seeds.append(pid)
                selected.update(dict.fromkeys(sorted(units)))
        result = self._material(hits, selected, seeds)
        pages = {pid: page_link(proof) for pid,proof in result["originals"].items()}
        return dict(result, suggested=seeds, pages=pages, mode="additional_reading")

    def _material(self, hits, selected, seeds=()):
        view = self.view
        refs, units, docs = {}, [], set()
        for uid in selected:
            self.check()
            version,link = self.groups[uid]
            uses = []
            for pid,role in link.evidence:
                row = view.positions[pid]
                whole = [doc for doc in hits if doc in row["whole"]]
                ensure(all(included(row["proof"],hits[doc]) for doc in whole), "fragment_as_source")
                relation = "whole" if whole else "overlap" if hits.keys() & row["windows"] else "outside"
                uses.append(dict(excerpt=pid,role=role,coverage=relation,hits=whole))
                refs[pid] = row["proof"]
                docs.update(row["windows"])
            ensure(any(u["hits"] or u["excerpt"] in seeds for u in uses), "missing_origin")
            units.append(dict(unit=uid,version=version,evidence=uses,needs_scope=link.needs_scope,
                              revisit=link.needs_context,state="machine_draft"))
        if docs:
            bound = route_documents.reconstruct(view,self.generation,*self.authority,sorted(docs),self.check)
            ensure(bound.keys()==docs, "incomplete_recheck")
        ensure(self._scope()==self.authority, "changed_access")
        return dict(units=units,originals=deepcopy(refs),publication=False,academic_acceptance=None)

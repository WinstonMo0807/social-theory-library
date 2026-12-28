"""Staff follow-up for a clipped source. Keep each ranked window and each original distinct."""
from collections import defaultdict

from ..academic_reading import ensure
from ..retrieval import route_documents
from . import selection_readings as selections


class WindowReadings(selections.SelectionReadings):
    """A short-lived reader for a scoped, current view. All addresses supplied by the service."""

    def __init__(self, user, generation, view, knowledge, check):
        super().__init__(user,generation,view,knowledge,check)
        self.near = defaultdict(set)
        for i,pid in enumerate(self.by_excerpt):
            if i%128==0:
                check()
            ref = view.positions[pid]["proof"]
            for s in ref["segments"]:
                self.near[ref["edition"],s["page_number"]].add(pid)

    def follow(self,item,hits):
        """Read up to twenty selected window addresses from a single edition.

        No unverified caller text, merged windows or reordered candidates. Ordinary search
        results without any visible draft in the scoped view are left untouched.
        """
        ensure(self._scope()==self.authority,"changed_access")
        ed = item["edition"]
        ensure(ed in self.view.scope and item["revision"]==self.view.scope[ed],"outside_scope")
        ensure(isinstance(hits,dict) and 0<len(hits)<=20,"batch_limit")
        numbers,near = set(),set()
        for doc,loc in hits.items():
            ensure(doc in self.view.documents and loc==self.view.documents[doc] and
                   (loc["edition"],loc["asset"],loc["revision"])==(ed,item["asset"],item["rev"])
                   and 0<len(loc["segments"])<=100,"different_window")
            for s in loc["segments"]:
                n = s["page_number"]
                numbers.add(n)
                near.update(self.near.get((ed,n),()))
        # Include disjoint qualifications even if none of their words were in the query.
        for uid in {u for pid in near for u in self.by_excerpt[pid]}:
            for pid,_ in self.groups[uid][1].evidence:
                ref = self.view.positions[pid]["proof"]
                ensure(ref["edition"]==ed and ref["rev"]==item["rev"],"outside_scope")
                numbers.update(s["page_number"] for s in ref["segments"])
        live = route_documents.reconstruct(self.view,self.generation,*self.authority,list(hits),self.check)
        ensure(live.keys()==hits.keys(),"incomplete_recheck")
        book = selections._read_pages(item,self.authority[0],numbers,self.check)
        prompts = []
        for loc in hits.values():
            ref = book.evidence([(s["page_number"],s["start"],s["end"]) for s in loc["segments"]])
            ensure(all(a["content_hash"]==b["content_hash"] for a,b in
                       zip(ref["segments"],loc["segments"],strict=True)),"window_text_changed")
            prompts.append(ref)
        responses = self.lookup_many(book,prompts)
        ensure(self._scope()==self.authority,"changed_access")
        return {doc:dict(reply,anchor=hits[doc]["anchor"],mode="source_followup")
                for doc,reply in zip(hits,responses,strict=True)}

"""Observe where a draft loses individual citations. Never infer argument quality from counts.

Inputs are revalidated search addresses, a restricted ResultReadings and its current
authority. Count one (draft, evidence) separately from a shared quoted passage.
"""
from collections import Counter,defaultdict

from ..academic_reading import ensure
from ..retrieval.parallel_reading import included

CONDITIONS=frozenset(("qualifies","opposes","revises"))


class Retention:
    def __init__(self,engine):
        self.engine=engine
        self.current()
        self.evidence={}
        self.uses=defaultdict(set)
        self.by_page=defaultdict(set)
        self.by_doc=defaultdict(set)
        self.stats=Counter()
        for uid,(version,link) in engine.groups.items():
            roles=dict(link.evidence)
            ensure(roles and len(roles)==len(link.evidence),"different_roles")
            self.evidence[uid]=roles
            self.stats.update(drafts=1,has_support=int("supports" in roles.values()),
                              multi=int(len(roles)>1),
                              has_condition=int(bool(CONDITIONS.intersection(roles.values()))))
            self.stats.update(roles.values())
            for pid in roles:
                self.uses[pid].add(uid)
        for pid in self.uses:
            entry=engine.view.positions[pid]
            ref=entry["proof"]
            self.by_page[ref["edition"],ref["segments"][0]["page_number"]].add(pid)
            for doc in entry["whole"]:
                self.by_doc[doc].add(pid)
            self.stats["split"]+=int(not entry["whole"])
        self.current()

    def current(self):
        e=self.engine
        ensure(e._scope()==e.authority,"changed_access")

    def visible(self,refs,documents):
        """Only one intact source window can establish presence of one quotation."""
        found=set()
        for i,doc in enumerate(dict.fromkeys(documents)):
            if i%64==0:
                self.engine.check()
            addr=refs[doc]
            view=self.engine.view
            ensure(addr["edition"] in view.scope and addr["segments"] and
                   (doc not in view.documents or addr==view.documents[doc]),"unverified_address")
            options=set()
            for s in addr["segments"]:
                options.update(self.by_page.get((addr["edition"],s["page_number"]),()))
            bound={pid for pid in options if included(view.positions[pid]["proof"],addr)}
            ensure(bound==self.by_doc.get(doc,set()),"different_coverage")
            found.update(bound)
        return found

    def describe(self,present):
        rows={}
        for uid in {u for pid in present for u in self.uses[pid]}:
            roles=self.evidence[uid]
            visible=roles.keys()&present
            hidden=roles.keys()-present
            rows[uid]=(visible,hidden)
        return rows

    def checkpoint(self,present):
        hits=self.describe(present)
        c=Counter(drafts=len(hits),questions=int(bool(hits)),distinct=len(present))
        for uid,(visible,hidden) in hits.items():
            roles=self.evidence[uid]
            support=any(roles[p]=="supports" for p in visible)
            c.update(full=int(not hidden),support=int(support),
                     support_alone=int(support and bool(hidden)),
                     support_missing_condition=int(support and any(roles[p] in CONDITIONS for p in hidden)),
                     condition_without_support=int(not support and any(roles[p] in CONDITIONS for p in visible)
                                                   and "supports" in roles.values()))
            for pid in hidden:
                c["missing_"+roles[pid]]+=1
        ensure(c["full"]<=c["drafts"] and c["support_missing_condition"]<=c["support_alone"],
               "wrong_coverage")
        return c

    def loss(self,initial,pool,final):
        """Separate exits before the shortlist, after it, and returns outside the shortlist."""
        lost=initial-final
        stats=Counter(exits=len(lost),early=len(lost-pool),late=len(lost&pool),
                      bypass=len(initial&final-pool),new=len(final-initial))
        for uid,roles in ((u,self.evidence[u]) for u in {u for pid in lost for u in self.uses[pid]}):
            if roles.keys()<=initial:
                stats["full_lost"]+=1
            if not any(roles[p]=="supports" for p in roles.keys() & initial & final):
                continue
            stats["same_support_lost_other"]+=1
            if any(roles[p] in CONDITIONS for p in roles.keys() & lost):
                stats["same_support_lost_condition"]+=1
        return stats

    def trace(self,record,stages):
        self.current()
        refs=record["refs"]
        raw,pool=stages
        ids=record["final"]
        ensure(0<len(ids)<=20 and len(set(ids))==len(ids)
               and (set(raw)|set(pool)|set(ids))<=refs.keys(),"unbound_ranking")
        marks={name:self.visible(refs,docs) for name,docs in
               (("initial",raw),("pool",pool),("final",ids),("top3",ids[:3]))}
        final=marks["final"]
        hits={d:refs[d] for d in ids}
        reply=self.engine.resolve(hits)
        rows=self.describe(final)
        ensure(reply["academic_acceptance"] is None and reply["publication"] is False
               and len(reply["units"])==len(rows) and {p["unit"] for p in reply["units"]}==rows.keys(),
               "incomplete_backlinks")
        for r in reply["units"]:
            uid=r["unit"]
            ensure(r["version"]==self.engine.groups[uid][0] and r["state"]=="machine_draft"
                   and [(p["excerpt"],p["role"]) for p in r["evidence"]]==list(self.evidence[uid].items())
                   and {p["excerpt"] for p in r["evidence"] if p["hits"]}==rows[uid][0],"different_roles")
        missing={pid for _,hidden in rows.values() for pid in hidden}
        ensure(reply["originals"].keys()==final|missing and all(
               ref==self.engine.view.positions[pid]["proof"] for pid,ref in reply["originals"].items()),
               "lost_sources")
        stats={k:self.checkpoint(v) for k,v in marks.items()}
        stats["loss"]=self.loss(marks["initial"],marks["pool"],final)
        stats["outside"]=Counter(excerpts=len(missing),
                                questions=int(bool(missing)),drafts=sum(bool(h) for v,h in rows.values()))
        self.current()
        return stats,marks

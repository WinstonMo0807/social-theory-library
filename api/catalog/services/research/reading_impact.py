"""Trace pending original-sentence checks to optional readings in authorized research questions.

Only a read-side impact calculation. Never drop a primary result or mutate stored reviews.
"""
from collections import defaultdict
from ..academic_reading import ensure
from .worksheet_sources import witnesses


class ReadingImpact:
    """Bind a scoped set of companion rows to exact, current machine drafts in one request."""
    def __init__(self, questions, current):
        current()
        self.current=current
        self.evidence={}
        self.questions={}
        self.bound=set()
        self.uses={}
        for q,rows in questions.items():
            order={}
            for row in rows:
                uid=row["unit"]
                pairs=tuple((p["excerpt"],p["role"]) for p in row["evidence"])
                stamp=(row["version"],pairs)
                ensure(uid not in order and pairs and row["state"]=="machine_draft"
                       and len(dict(pairs))==len(pairs) and self.evidence.setdefault(uid,stamp)==stamp,
                       "changed_suggestion")
                order[uid]=tuple(dict(pairs))
            self.questions[q]=order

    def bind(self, view, records):
        """EditionReview must be restricted to this edition's eligible, rebound suggestions."""
        self.current()
        units=view.entries.keys()
        ensure(units and not self.bound.intersection(units) and units<=self.evidence.keys(),"foreign_suggestion")
        for uid,entry in view.entries.items():
            pairs=tuple((p["ref"]["id"],p["role"]) for p in entry["selected"])
            ensure(pairs==self.evidence[uid][1],"changed_role")
        uses=witnesses(records,units)
        ensure(not self.uses.keys() & uses.keys(),"ambiguous_sentence")
        self.uses.update(uses)
        self.bound.update(units)
        self.current()

    def check(self):
        self.current()
        ensure(self.bound==self.evidence.keys(),"incomplete_suggestions")

    def impact(self, sentences):
        """Count only excerpts with no other remaining path in this question's supplements."""
        off=frozenset(sentences)
        self.check()
        ensure(off<=self.uses.keys(),"unknown_sentence")
        direct=set()
        context=set()
        for mid in off:
            cited,other=self.uses[mid]
            direct.update(cited)
            context.update(other)
        hidden=direct|context
        result={}
        for q,rows in self.questions.items():
            touched=hidden & rows.keys()
            if not touched:
                continue
            affected={p for u in touched for p in rows[u]}
            retained={p for u in rows.keys()-hidden for p in rows[u]}
            result[q]=dict(cited=len(touched & direct),context_only=len(touched-direct),
                           remaining=len(rows)-len(touched),lost=len(affected-retained),
                           shared=len(affected & retained))
        self.check()
        ensure(frozenset(sentences)==off,"changed_holds")
        return result

    def reach(self, check):
        """Group repeated uses before an operator opens an original, without exposing the questions."""
        self.check()
        question_ids=defaultdict(set)
        for q,rows in self.questions.items():
            for uid in rows:
                question_ids[uid].add(q)
        counts={}
        for i,(mid,(cited,context)) in enumerate(self.uses.items()):
            if i%64==0:
                check()
            counts[mid]=len({q for uid in cited|context for q in question_ids[uid]})
        self.check()
        return counts

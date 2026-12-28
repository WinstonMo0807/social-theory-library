"""Reopen verified locations for *questions*, even while the interpretation is withheld.

This independent navigation projection takes the original replies, never arbitrary graph edges.
No prompt or model text becomes evidence. Membership never implies that an answer was correct.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from ..academic_links import ResearchLinks
from . import speech_evidence as speech, continuous_notes as cn

VERSION = "inquiry-locations-1"


def _node(kind,refs,parents=(),**fields):
    row = dict(kind=kind,refs=list(dict.fromkeys(refs)),parents=list(parents),
               state="machine_candidate",protocol=VERSION,approval="unreviewed",voice="未明",
               speaker_verified=False,publication_eligible=False,retrieval_eligible=False,**fields)
    return dict(row,id=digest(row))


def _framing(window,decision,answer):
    label = answer["reply"]["称谓"].strip()
    generic = bool(label and label in set(cn.au.VOICES)|{"作者本人","原作者","原文作者","本人","无","未知","未提及"})
    matched = {}
    for p in decision["proofs"]:
        if p["role"]!="supports" or p["remote"]:
            continue
        parent = p["parent"]
        text = "".join(window.book.verify(parent))
        for frame in speech.frames(text,[label] if label and not generic else []):
            parts = {role:cn.narrow(window.book,parent,*span) for role,span in frame["spans"].items()}
            point = dict(sentence=parent["id"],parts=parts,mode=frame["mode"])
            matched[digest(point)] = point
    return generic,list(matched.values())


class Locations:
    def __init__(self,w,checked,model,check,withdrawn=()):
        book = w.book
        off = set(withdrawn)
        hidden = any(book.source.get(k) in off for k in ("work","edition","asset","rev","revision","scope"))
        nodes,verified,groups = {},{},{}
        for probe,answer in checked:
            check()
            row = w.bind(probe,model,answer)
            generic,frames = _framing(w,row,answer)
            refs = {k:w.lines[w.by_id[k]].row.proof for k in row["source_ids"]}
            for p in row["proofs"]:
                ensure(refs[p["parent"]["id"]]==p["parent"],"foreign_sentence")
                ref = p["ref"]
                refs[ref["id"]] = ref
            if row["speaker"]:
                refs[row["speaker"]["id"]] = row["speaker"]
            for frame in frames:
                for ref in frame["parts"].values():
                    refs[ref["id"]] = ref
            for uid,ref in refs.items():
                book.verify(ref)
                ensure(uid==ref["id"],"ref")
                if any(s["page_id"] in off for s in ref["segments"]):
                    off.add(uid)
            provenance = [probe.key,probe.source,row["input"],row["response"]]
            if hidden or off.intersection(provenance):
                continue
            q = _node("reading_question",refs,edition=book.source["edition"],input=row["input"],
                      origin=probe.key,source=probe.source,response=row["response"],question=probe.question,
                      question_source="machine",unconfirmed=True)
            uid = q["id"]
            ensure(uid not in nodes,"duplicate_question")
            nodes[uid] = q
            verified.update(refs)
            parents = {}
            clips = {}
            for p in row["proofs"]:
                sid = p["parent"]["id"]
                cid = p["ref"]["id"]
                parents[sid] = None
                clips[cid] = sid
            # One original sentence may be used in multiple readings without agreeing in meaning.
            for cid,sid in clips.items():
                link = _node("selected_text",[cid,sid],[uid],sentence=sid,clip=cid)
                nodes[link["id"]] = link
                if link["id"] in off:
                    off.add(uid)
            groups[uid] = dict(input=row["input"],generic=generic,frames=frames,
                               parents=list(parents),clips=list(clips))
        self.graph = ResearchLinks(list(nodes.values()),verified,withdrawn=off)
        self.sources = {k:v for k,v in verified.items() if k in self.graph.incoming}
        self.by_input = {v["input"]:v for k,v in groups.items() if k in self.graph.nodes}
        self.by_sentence = defaultdict(set)
        self.by_excerpt = defaultdict(set)
        for link in self.graph.collection(kind="selected_text"):
            question = self.graph.nodes[link["parents"][0]]
            self.by_sentence[link["sentence"]].add(question["input"])
            self.by_excerpt[link["clip"]].add(question["input"])
        ensure(not self.graph.collection(kind="relation") and not self.graph.collection(kind="reading_lead")
               and not self.graph.collection(kind="wiki_block"),"unexpected_judgment")
        self.stamp = digest([VERSION,book.snapshot,self.graph.nodes,self.by_input])

    def other_questions(self,handle,exact=False):
        ensure(handle in self.by_input,"hidden")
        table,key = (self.by_excerpt,"clips") if exact else (self.by_sentence,"parents")
        return sorted({other for k in self.by_input[handle][key] for other in table.get(k,()) if other!=handle})

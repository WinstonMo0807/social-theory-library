"""Private, request-scoped source blocks. Rebuild from verified locations, never from summaries."""
from collections import defaultdict
import re

from ..academic_links import ResearchLinks
from ..academic_notebook import Notebook, _projection
from ..academic_reading import digest, ensure
from .speaker_index import VERSION


def spelling_key(term):
    # Same treatment of layout whitespace as MentionIndex.scan.
    return (" " if re.search("[a-zA-Z]",term) else "").join(term.split())


def ambiguous_forms(entries):
    objects=defaultdict(set)
    for entry in entries.values():
        objects[spelling_key(entry["term"])].add((entry["kind"],entry["target"]))
    return {name for name,targets in objects.items()
            if len(targets)>1 or any(target in ("","None",None) for _,target in targets)}


def verify_position(item, page, p, entries):
    """Use the checked revision and the original speech/mention IDs, including every qualifier."""
    ensure(p["edition"]==item["edition"] and str(page.document_revision_id)==item["rev"]
           and str(page.pk)==p["uid"] and page.page_number==p["page"]
           and digest(page.text)==page.content_hash==p["checksum"],"wrong_source_page")
    def ref(a,b):
        ensure(0<=a<b<=len(page.text),"invalid_span")
        return digest([item["rev"],[(str(page.pk),a,b,digest(page.text[a:b]))]])
    a,b=p["left"],p["right"]
    term=entries[p["term"]]
    ensure(term["kind"]=="person" and term["target"]==p["identity"]
           and spelling_key(page.text[a:b])==spelling_key(term["term"])
           and p["start"]<=a<b<=p["end"] and ref(a,b)==p["name"]
           and digest(["mention",p["name"],p["term"]])==p["mention"]
           and ref(p["start"],p["end"])==p["proof"]
           and digest([VERSION,p["mention"],p["proof"],p["frames"]])==p["id"],"bad_person_location")
    for frame in p["frames"]:
        spans=frame["spans"]
        ensure(p["start"]<p["cut"]<=p["end"] and spans["speaker"]==[a,b,p["name"]]
               and b<=spans["reporting"][0]<spans["reporting"][1]<=spans["proposition"][0],
               "bad_reporting_order")
        proof=ref(p["start"],p["cut"])
        ids={}
        for field,(x,y,key) in spans.items():
            ensure(p["start"]<=x<y<=p["cut"] and ref(x,y)==key,"bad_speech_location")
            ids[field]=key
        ensure(frame["id"]==digest(["speech-loci-1",proof,ids]) and frame["refs"][0]==proof and
               set(frame["refs"])=={proof,*ids.values()},"changed_speech_frame")


class Reports:
    """One local graph per authorized request. A cross-work view needs two surviving works."""
    def __init__(self, allowed, entries):
        self.allowed=allowed
        self.entries=entries
        self.conflicts=ambiguous_forms(entries)
        self.records={}
        self.verified=set()
        self.extracts={}
        self.blocks={}

    def _add(self,*nodes):
        for node in nodes:
            ensure(self.records.setdefault(node["id"],node)==node,"inconsistent_node")

    def add(self,page,p):
        """The caller has already checked the active lexicon and scoped speaker_index.collect."""
        item=self.allowed.get(p["edition"])
        ensure(item and p["category"]=="report" and len(p["frames"])==1
               and not p["frames"][0]["flags"] and p["id"] not in self.blocks
               and spelling_key(self.entries[p["term"]]["term"]) not in self.conflicts,
               "not_a_unique_report")
        verify_position(item,page,p,self.entries)
        frame,=p["frames"]
        refs=list(dict.fromkeys([p["proof"],*frame["refs"]]))
        self.verified.update(refs)
        name=dict(id=p["mention"],kind="mention",state="machine_candidate",
                  refs=[p["name"]],parents=[])
        utterance=dict(id=frame["id"],kind="speech_location",state="machine_candidate",
                       refs=frame["refs"],parents=[])
        passage=dict(id=p["id"],kind="person_passage",state="machine_draft",refs=refs,
                     parents=[p["mention"],frame["id"]])
        block=_projection("report_excerpt",[passage],about=p["id"],target=p["identity"],
                          edition=p["edition"],work=item["work"],term=p["term"],
                          spans=frame["spans"],attribution_confirmed=False,publication_eligible=False)
        # This edge can only return an exact source location for private reading.
        link=_projection("excerpt_location",[block],about=p["id"],target=p["identity"],
                         edition=p["edition"],work=item["work"])
        self._add(name,utterance,passage,block,link)
        self.blocks[p["id"]]=block
        self.extracts[p["id"]]={field:page.text[x:y] for field,(x,y,_) in frame["spans"].items()}

    def review(self,book,p,linked):
        """Only after a verified replay. Drafts may populate review tasks, never location lookup."""
        block=self.blocks[p["id"]]
        ensure(book.source["edition"]==block["edition"] and book.source["work"]==block["work"]
               and book.source["rev"]==self.allowed[block["edition"]]["rev"],"wrong_draft_source")
        unit=linked["output"]["unit"]
        if not unit:
            return None
        reply,=[r for r in linked["records"] if r["kind"]=="reading_reply"]
        ensure(reply["unit"]==unit["id"] and reply["refs"]==[p["proof"]] and
               unit["input"]==reply["input"] and unit["review_flags"] and
               [e["ref"]["id"] for e in unit["evidence"]]==[p["proof"]] and
               unit["speech"]["attribution_confirmed"] is False,"unbound_draft")
        notes=Notebook([unit],{block["edition"]:book})
        ensure(not notes.graph.collection(kind="reading_lead"),"unreviewed_lead")
        claim=notes.graph.nodes[unit["id"]]
        wiki=notes.graph.nodes[notes.notes[unit["id"]]]
        self.verified.update(notes.proofs)
        # The original replay remains in the archive. Its use in this dossier also
        # depends on the exact boundaries and the identity of this report.
        self._add(reply,dict(claim,parents=[reply["id"],p["id"]]),wiki)
        task=_projection("report_review",[block,wiki],about=p["id"],publication_eligible=False,
                         retrieval_eligible=False)
        self._add(task)
        return task["id"]

    def view(self,*,phrase="",across=False,withdrawn=()):
        """Choose eligible blocks before computing any backlinks, collection size or work count."""
        graph=ResearchLinks(self.records.values(),self.verified,withdrawn=withdrawn)
        groups=defaultdict(list)
        for loc in graph.collection(kind="excerpt_location"):
            if phrase in self.extracts[loc["about"]]["proposition"]:
                groups[loc["target"]].append(loc)
        rows={}
        for group in groups.values():
            works=len({r["work"] for r in group})
            if across and works<2:
                continue
            for loc in group:
                key=loc["about"]
                rows[key]=dict(block=loc["parents"][0],works=works,locations=len(group),
                               fields=self.extracts[key])
        return graph,rows

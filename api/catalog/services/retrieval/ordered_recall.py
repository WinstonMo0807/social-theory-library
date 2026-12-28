"""Find other passages with a source-bound phrase and a definition or qualification.

The question can nominate a string but cannot manufacture a word, speaker,
theoretical link or independent witness. Only target books pre-authorized by
the caller are scanned. Backlinks are reconstructed from the selected books.
"""
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..academic_reading import digest,ensure
from ..academic_links import ResearchLinks
from . import continuous_links as links,ordered_compilation as oc
from .section_recall import TOKEN,terms
from .wiki_match import FILLER

VERSION="ordered-phrase-1"


@dataclass
class Origins:
    graph: ResearchLinks
    proofs: dict
    probes: dict
    edition: str


def proposals(text,unit,known):
    """Exact common runs. Short forms require a verified vocabulary entry."""
    offered={}
    for line in (unit["question"],unit["statement"]):
        for i,j,size in SequenceMatcher(None,text,line,autojunk=False).get_matching_blocks():
            for match in TOKEN.finditer(text,i,i+size):
                a,b=match.span()
                word=text[a:b]
                if len(word)>24 or len(word)<2 or word.casefold() in FILLER:
                    continue
                if word.isascii() and ((a and text[a-1].isascii() and text[a-1].isalpha()) or
                                      (b<len(text) and text[b].isascii() and text[b].isalpha())):
                    continue
                if word not in known and (len(word)<(5 if word.isascii() else 4)
                                          or not terms(word).keys()-FILLER):
                    continue
                offered.setdefault(word,(a,b))
    return offered


def origins(book,notebook,known,check):
    ed=book.source["edition"]
    ensure(notebook.editions=={ed:book.source["revision"]},"wrong_edition")
    nodes=list(notebook.graph.nodes.values())
    proofs=dict(notebook.proofs)
    probes={}
    for uid,block in notebook.notes.items():
        check()
        unit=notebook.graph.nodes[uid]
        if unit.get("protocol")!=oc.VERSION:
            continue
        ensure(unit["edition"]==ed and unit["state"]=="machine_candidate" and
               unit["approval"]=="unreviewed" and unit["speaker_verified"] is False and
               not unit["retrieval_eligible"] and not unit["publication_eligible"] and
               unit.get("owner") is None and unit["voice"]=="未明","wrong_origin")
        candidates={}
        keys=set()
        pages=[]
        for row in unit["evidence"]:
            ref=row["ref"]
            text="".join(book.verify(ref))
            pages.extend(s["page_number"] for s in ref["segments"])
            if row["role"]!="supports":
                continue
            keys.update(terms(text).keys()-FILLER)
            for word,(a,b) in proposals(text,unit,known).items():
                candidates.setdefault(word,(ref,a,b))
        # Bound work per interpretation. The admission limit applies only to optional lookup.
        for word in sorted(candidates,key=lambda s:(s not in known,-len(s),s))[:3]:
            ref,a,b=candidates[word]
            proof=oc.clauses.cn.narrow(book,ref,a,b)
            ensure("".join(book.verify(proof))==word and ref["id"] in unit["refs"],"invented_form")
            proofs[proof["id"]]=proof
            meta=dict(kind="lookup_form",version=VERSION,unit=uid,parents=[block],state="machine_candidate",
                      edition=ed,refs=list(dict.fromkeys([proof["id"],ref["id"]])),listed=word in known,
                      meaning="unverified",speaker_verified=False,retrieval_eligible=False,publication_eligible=False)
            form=digest(meta)
            node=dict(meta,id=form)
            nodes.append(node)
            block_meta=dict(kind="wiki_block",about=form,state="machine_draft",edition=ed,
                            parents=[form],refs=node["refs"],retrieval_eligible=False,publication_eligible=False)
            evidence=digest(block_meta)
            nodes.append(dict(block_meta,id=evidence))
            probes[form]=links.Probe(form,book.snapshot,evidence,proof,word,
                                     frozenset(keys-terms(word).keys()),min(pages),max(pages))
    graph=ResearchLinks(nodes,proofs)
    ensure(len(graph.nodes)==len(nodes),"missing_source")
    return Origins(graph,proofs,probes,ed)


def trace(origins,book,check,*,withdrawn=()):
    """One volume sweep, keeping only candidate comparisons with material on both sides."""
    off=set(withdrawn)
    if any(book.source.get(k) in off for k in ("scope","work","edition","asset","rev","revision")):
        return [],{},ResearchLinks([],[])
    enabled=[v for v in origins if v.edition not in off]
    active={}
    for v in enabled:
        for ref in v.proofs.values():
            if any(s["page_id"] in off for s in ref["segments"]) or any(
                    ref.get(k) in off for k in ("work","asset","rev","revision")):
                off.add(ref["id"])
        for form,probe in v.probes.items():
            ensure(form not in active and probe.ref["edition"]==v.edition and
                   probe.block in v.graph.nodes and probe.ref["id"] in v.proofs,"unbound_seed")
            active[form]=probe
    enabled_graph=links.graph(enabled,[],withdrawn=off)
    selected=[probe for probe in active.values() if probe.block in enabled_graph.nodes]
    if not selected:
        return [],{},enabled_graph
    rows,counts=links.scan(book,selected,check)
    valid=[]
    for row in rows:
        check()
        seed=active[row["record"]["origin"]]
        word,=book.verify(row["word"])
        ensure(word==seed.word and row["record"]["edition"]==book.source["edition"] and
               row["record"]["cue"] in links.CUES and row["record"]["meaning"]=="unverified",
               "wrong_reading")
        for k in ("line","word","signal"):
            book.verify(row[k])
            if any(s["page_id"] in off for s in row[k]["segments"]):
                off.add(row[k]["id"])
        if row["record"]["id"] not in off and not off.intersection(row["record"]["refs"]):
            valid.append(row)
    graph=links.graph(enabled,valid,withdrawn=off)
    ensure(all(x["record"]["id"] in graph.nodes for x in valid),"lost_dependency")
    return valid,counts,graph

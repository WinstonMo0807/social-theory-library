"""Private, reproducible note projections. Source authority belongs to the caller's live snapshot."""
from collections import deque
import re

from .academic_links import ResearchLinks
from .academic_reading import digest, ensure
from .academic_wiki import page_link


def _projection(kind,parents,**fields):
    row=dict(kind=kind,state="machine_draft",parents=[row["id"] for row in parents],
             refs=list(dict.fromkeys(k for row in parents for k in row["refs"])),**fields)
    return dict(row,id=digest(row))


def _text(s):
    # No embeds, external destinations or inline HTML from the model/lexicon.
    return re.sub(r'([^\w\u3400-\u9fff\s])',r'\\\1'," ".join(s.split()))


class Notebook:
    """Immutable edition views. Keep mention, interpretation and argument links distinct."""
    def __init__(self, records, books, *, withdrawn=(), mentions=None):
        verified={}
        revisions={}
        for ed,book in books.items():
            ensure(ed==book.source["edition"],"invalid_edition")
            revisions[ed]=book.source["revision"]
        rows=[]
        for row in records:
            if row.get("owner") is not None or row["state"]!="machine_candidate":
                continue
            if row["kind"]=="relation":
                rows.append(row)
                continue
            ed=row["edition"]
            if ed not in books:
                continue
            refs=[]
            for item in row["evidence"]:
                proof=item["ref"]
                ensure(proof["edition"]==ed,"foreign_source")
                books[ed].verify(proof)
                verified[proof["id"]]=proof
                refs.append(proof["id"])
            ensure("refs" not in row or row["refs"]==refs,"evidence_substitution")
            for facet in row.get("facets",[]):
                proof=facet["ref"]
                parent=facet["sentence"]
                ensure(parent in refs,"foreign_sentence")
                books[ed].verify(proof)
                part,=proof["segments"]
                seg,=verified[parent]["segments"]
                ensure(seg["page_id"]==part["page_id"] and seg["start"]<=part["start"]<part["end"]<=seg["end"],
                       "outside_sentence")
                verified[proof["id"]]=proof
                if proof["id"] not in refs:
                    refs.append(proof["id"])
            rows.append(dict(row,refs=refs,parents=[]))
        # The original positional index supplies these; never accept a cross-scope link.
        if mentions:
            entries,proofs=mentions
            for row in entries:
                if row.get("owner") is not None or row["edition"] not in books:
                    continue
                ensure(row["kind"]=="mention" and not row["parents"] and
                       row["state"]=="machine_candidate","bad_mention")
                key,=row["refs"]
                proof=proofs[key]
                book=books[row["edition"]]
                exact,=book.verify(proof)
                ensure(proof["id"]==key and "".join(row["term"].split())=="".join(exact.split())
                       and row["id"]==digest(["mention",key,row["term_id"]]),"wrong_mention")
                verified[key]=proof
                rows.append(row)
        sources=ResearchLinks(rows,verified,withdrawn=withdrawn)
        blocks=[]
        for row in sources.nodes.values():
            if row["kind"]=="relation":
                ensure(row["parents"]==[row["subject"],row["target"]] and
                       row["subject"]!=row["target"] and len(row["refs"])>=2,"direction")
                a,b=(set(sources.nodes[x]["refs"]) for x in row["parents"])
                refs=set(row["refs"])
                ensure(refs<=a|b and refs&a and refs&b,"missing_side")
                block=_projection("argument",[row],predicate=row["predicate"],reason=row["reason"])
                blocks.append(block)
            else:
                block=row
            mention=block["kind"]=="mention"
            # Separate the navigation-only index. A mention can never create a query boost.
            wiki=_projection("mention_note" if mention else "wiki_block",[block],
                             about=row["id"],edition=row.get("edition"))
            blocks.append(wiki)
            parents=[sources.nodes[k] for k in row.get("parents",())]
            if not mention and all(not r.get("review_flags") and r.get("voice")!="未明"
                                   for r in [row,*parents]):
                blocks.append(_projection("reading_lead",[wiki],about=row["id"]))
        graph=ResearchLinks([*sources.nodes.values(),*blocks],verified,withdrawn=withdrawn)
        self.graph=graph
        self.editions=revisions
        self.proofs={k:v for k,v in verified.items() if k in graph.incoming}
        self.notes={n["about"]:n["id"] for n in graph.nodes.values()
                    if n["kind"] in ("wiki_block","mention_note")}

    def local(self,root,*,depth=2,limit=30):
        ensure(type(depth) is int and 0<=depth<=3 and type(limit) is int and 1<=limit<=100,"bounds")
        ensure(root in self.graph.nodes or root in self.proofs,"missing_node")
        queue=deque([(root,0)])
        seen={root}
        output=[]
        while queue:
            key,distance=queue.popleft()
            output.append((key,distance))
            if distance>=depth or len(seen)>=limit:
                continue
            row=self.graph.nodes.get(key,{})
            for child in [*row.get("parents",()),*row.get("refs",()),*self.graph.incoming.get(key,())]:
                if child not in seen:
                    queue.append((child,distance+1))
                    seen.add(child)
                if len(seen)>=limit:
                    break
        return output

    def markdown(self,selected):
        """Render only explicitly selected draft blocks, without exporting any original body."""
        ensure(selected and len(selected)==len(set(selected)) and set(selected)<=self.notes.keys(),"selection")
        lines=["# STL · 私有核读草稿","","原句位置锁定至指定修订。提及、释义和关系均待核。",""]
        for key in selected:
            row=self.graph.nodes[key]
            if row["kind"]=="mention":
                body="待辨词形 "+_text(row["term"])
            elif row["kind"]=="relation":
                ensure(set(row["parents"])<=set(selected),"select_both_sides")
                left,right=(self.notes[k] for k in row["parents"])
                body=f"[[#^{left}]] → {_text(row['predicate'])} → [[#^{right}]]  "+_text(row["reason"])
            else:
                body=" · ".join(_text(row.get(k,"")) for k in ("kind","voice","stance","statement","scope"))
            anchors=[]
            for rid in row["refs"]:
                ref=self.proofs[rid]
                coords="、".join(f"{s['page_number']} 页 {s['start']}–{s['end']}" for s in ref["segments"])
                anchors.append(f"[{coords}]({page_link(ref)})")
            lines.extend([body+" "+" ".join(anchors)+" ^"+self.notes[key],""])
        return "\n".join(lines)

    def dependency_map(self):
        return {key:dict(kind=n["kind"],parents=n["parents"],refs=n["refs"])
                for key,n in self.graph.nodes.items()}

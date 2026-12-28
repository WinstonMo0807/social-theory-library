"""Keep each revision page's exact whitespace between independently anchored pieces.

A page witness can complete only a recorded blank gap. It cannot stand in for
a lost or withdrawn anchor, a different version, or a missing word.
"""
from collections import defaultdict

from .edition_proofs import Projection,digest,ensure,match,wording


class PageProjection(Projection):
    def __init__(self,receipt,rows,book,locations,check,withdrawn=()):
        off=set(withdrawn)
        src=book.source
        pages={p.number:p for p in book.pages}
        self.page_sources=defaultdict(list)
        disabled={p.number for p in pages.values() if p.key in off}
        for ref,record in receipt["proofs"].items():
            if any(n in disabled for n,_,_ in record["spans"]):
                off.add(ref)
        super().__init__(receipt,rows,book,locations,check,off)
        if any(src[k] in off for k in ("work","edition","asset","rev","revision","scope")):
            return
        anchors=receipt["anchors"]
        usable={key for key,v in anchors.items() if key not in off and match(src,key,v,locations.get(key))}
        for uid,record in receipt["proofs"].items():
            if not record["missing"] or uid in off:
                continue
            check()
            parts=record["parts"]
            if not parts or any(k not in usable for k,_,_ in parts):
                continue
            spans=record["spans"]
            ref=book.evidence(spans)
            ensure(ref["id"]==uid,"stale_page_proof")
            extras=[]
            events=defaultdict(list)
            for k,a,b in parts:
                n,lo,hi,_=anchors[k]
                ensure(lo<=a<b<=hi,"outside_anchor")
                events[n].append((a,b,locations[k]["exact"][a-lo:b-lo]))
            for n,a,b in record["missing"]:
                page=pages[n]
                ensure(0<=a<b<=len(page.text) and digest(page.text)==page.checksum,"stale_page")
                text=page.text[a:b]
                if not text.isspace():
                    break
                stamp=dict(kind="revision_page_whitespace",page_id=page.key,page_number=n,
                           revision=src["rev"],page_hash=page.checksum,start=a,end=b,checksum=digest(text))
                stamp["id"]=digest(stamp)
                if stamp["id"] in off:
                    break
                extras.append(stamp)
                events[n].append((a,b,text))
            else:
                # Reconstruct each original span separately. No normalization,
                # invented separators or interpolation across unselected ranges.
                lines=[]
                for n,a,b in spans:
                    found=sorted(x for x in events[n] if a<=x[0]<b)
                    cursor=a
                    for x,y,value in found:
                        ensure(x==cursor and y<=b and len(value)==y-x,"overlap_or_hole")
                        events[n].remove((x,y,value))
                        cursor=y
                    ensure(cursor==b,"truncated")
                    lines.append("".join(x[2] for x in found))
                ensure(not any(events.values()) and lines==book.verify(ref),"page_mismatch")
                self.page_sources[uid]=extras
                self.lines[uid]=lines
                self.by_ref[uid]=parts
                for key,_,_ in parts:
                    self.by_anchor[key].add(uid)
                for stamp in extras:
                    self.by_anchor[stamp["id"]].add(uid)
        for uid,record in receipt["proofs"].items():
            if uid in self.lines:
                for n,_,_ in record["spans"]:
                    self.by_anchor[pages[n].key].add(uid)
        off.update(set(receipt["proofs"])-self.lines.keys())
        self.graph=wording.network(rows,off)
        self.rows={r["id"]:r for r in rows if r["id"] in self.graph.nodes}

    def draft(self,block):
        packet=super().draft(block)
        if packet:
            for row in packet["sources"].values():
                for role in row["roles"].values():
                    role["page_sources"]=self.page_sources.get(role["evidence"],[])
        return packet


def sheet(view,block,locs):
    """Export one working note to the already-authorized editor's process only."""
    from .research_review import citation
    note=view.draft(block)
    if note is None:
        return None
    links={}
    for source in note["sources"].values():
        for role in source["roles"].values():
            for key,_,_ in role["parts"]:
                if key not in links:
                    links[key]=citation(locs[key])
    return dict(note,links=links,review_required=True,can_reuse_as_source=False)

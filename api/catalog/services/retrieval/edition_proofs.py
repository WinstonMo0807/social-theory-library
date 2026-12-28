"""Resolve scholar-facing Wiki blocks to evidence across index windows.

Receipts contain ranges and identities only. A missing locator suppresses
dependent blocks from this projection, never a book or an independent reading.
"""
from collections import defaultdict

from ..academic_reading import digest,ensure
from . import wording_passages as wording


def pieces(page,start,end,intervals):
    """Deterministic minimum cover of one continuous span, with explicit gaps.

    Keep the first selected anchor even if other windows could cover it.
    Replacing a withdrawn citation requires a new receipt and a new review.
    """
    ensure(all(type(n) is int for n in (page,start,end)) and page>0 and 0<=start<end,"invalid_range")
    cursor=start
    result=[]
    missing=[]
    while cursor<end:
        choices=[(a,b,key) for a,b,key in intervals if a<=cursor<b]
        if not choices:
            stop=min([end]+[a for a,_,_ in intervals if a>cursor])
            missing.append([page,cursor,stop])
        else:
            a,b,key=min(choices,key=lambda item:(-item[1],-item[0],item[2]))
            stop=min(end,b)
            result.append([key,cursor,stop])
        cursor=stop
    return result,missing


def compile_book(book,plan,rows,check):
    src=book.source
    info=plan["info"]
    ensure(plan["source_complete"] and info["text_hash"]==src["text_hash"] and
           all(src[k]==info["source"][k] for k in ("work","edition","asset","rev","revision","access","scope")),
           "stale_edition")
    intervals=defaultdict(set)
    anchors={}
    ids=set()
    for group in plan["groups"]:
        check()
        ensure(group["id"]==digest([info,group["rows"]]),"changed_group")
        for key,n,a,b,anchor,checksum,_ in group["rows"]:
            ensure(key not in ids and anchor and 0<n<=len(book.pages),"unbound_window")
            ids.add(key)
            page=book.pages[n-1]
            ensure(0<=a<b<=len(page.text) and digest(page.text[a:b])==checksum,"window_text")
            binding=[n,a,b,checksum]
            ensure(anchors.setdefault(anchor,binding)==binding,"ambiguous_anchor")
            intervals[n].add((a,b,anchor))
    ensure(len(ids)==info["expected"],"incomplete")
    proofs={}
    used={}
    for row in rows:
        check()
        ensure(row["edition"]==src["edition"] and row["state"]=="machine_candidate" and
               not row["publication_eligible"] and not row["retrieval_eligible"],"unexpected_record")
        for ref,spans in row["roles"].values():
            ensure(book.evidence(spans)["id"]==ref,"proof_changed")
            if ref in proofs:
                continue
            parts=[]
            gaps=[]
            for n,a,b in spans:
                part,missing=pieces(n,a,b,intervals[n])
                parts.extend(part)
                gaps.extend(missing)
                for key,_,_ in part:
                    used[key]=anchors[key]
            proofs[ref]=dict(parts=parts,missing=gaps,spans=spans)
    return dict(source=src,anchors=used,proofs=proofs,rows=digest(rows),state="unreviewed",
                retrieval_eligible=False,publication_eligible=False)


def match(src,key,binding,loc):
    """The anchored quote, distinct from the subset used in a Wiki role."""
    n,a,b,checksum=binding
    if not loc or loc["anchor_id"]!=key or (loc["work_id"],loc["edition_id"],loc["asset_id"],
            loc["document_revision_id"])!=(src["work"],src["edition"],src["asset"],src["rev"]):
        return False
    if len(loc["segments"])!=1 or digest(loc["exact"])!=checksum or loc["content_hash"]!=digest([loc["exact"]]):
        return False
    s=loc["segments"][0]
    return (s["validation"]=="verified_text" and s["offset_unit"]=="unicode_code_point" and
            (s["page_number"],s["start"],s["end"])==(n,a,b) and b-a==len(loc["exact"]) and
            s["exact"]==loc["exact"])


class Projection:
    def __init__(self,receipt,rows,book,locations,check,withdrawn=()):
        ensure(receipt["state"]=="unreviewed" and receipt["rows"]==digest(rows) and
               not receipt["publication_eligible"] and not receipt["retrieval_eligible"] and
               book.source==receipt["source"],"changed_edition")
        src=book.source
        off=set(withdrawn)
        if any(src[k] in off for k in ("work","edition","asset","rev","revision","scope")):
            off.update(receipt["proofs"])
        anchors=receipt["anchors"]
        live={key for key,v in anchors.items() if key not in off and match(src,key,v,locations.get(key))}
        self.by_anchor=defaultdict(set)
        self.by_ref={}
        self.lines={}
        for i,(ref,record) in enumerate(receipt["proofs"].items()):
            if not i%64:
                check()
            parts=record["parts"]
            if ref in off or record["missing"] or not parts or any(k not in live for k,_,_ in parts):
                off.add(ref)
                continue
            spans=record["spans"]
            ensure(book.evidence(spans)["id"]==ref,"evidence_identity")
            j=0
            lines=[]
            for n,a,b in spans:
                cursor=a
                chunks=[]
                while cursor<b:
                    ensure(j<len(parts),"missing_piece")
                    key,x,y=parts[j]
                    page,left,right,_=anchors[key]
                    ensure(n==page and left<=x==cursor<y<=min(right,b),"discontinuous")
                    chunks.append(locations[key]["exact"][x-left:y-left])
                    self.by_anchor[key].add(ref)
                    cursor=y
                    j+=1
                text="".join(chunks)
                ensure(text==book.pages[n-1].text[a:b],"quote_mismatch")
                lines.append(text)
            ensure(j==len(parts),"extra_piece")
            self.lines[ref]=lines
            self.by_ref[ref]=parts
        required={k for r in rows for k in r["refs"]}
        ensure(required==set(receipt["proofs"]),"wrong_manifest")
        self.graph=wording.network(rows,off)
        self.rows={r["id"]:r for r in rows if r["id"] in self.graph.nodes}

    def backlinks(self,anchor):
        return sorted(key for key in self.graph.affected(self.by_anchor.get(anchor,()))
                      if self.graph.nodes[key]["kind"]=="wiki_block")

    def draft(self,block):
        """Resolve all dependencies including a separate speaking frame. Never publish automatically."""
        v=self.graph.nodes.get(block)
        if not v or v["kind"]!="wiki_block":
            return None
        dependencies={}
        stack=list(v["parents"])
        while stack:
            uid=stack.pop()
            if uid in dependencies:
                continue
            row=self.rows[uid]
            roles={name:dict(evidence=ref,spans=spans,segments=self.lines[ref],parts=self.by_ref[ref])
                   for name,(ref,spans) in row["roles"].items()}
            dependencies[uid]=dict(origin=row["origin"],roles=roles,flags=row["flags"])
            stack.extend(self.graph.nodes[uid]["parents"])
        return dict(id=block,edition=v["edition"],focus=v["parents"][0],sources=dependencies,
                    state="machine_draft",speaker_verified=False,publication_eligible=False,retrieval_eligible=False)

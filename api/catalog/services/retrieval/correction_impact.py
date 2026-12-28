"""Preview the scope of an erratum in an authorized edition. No automatic rebasing."""
from collections import defaultdict

from ..academic_reading import digest, ensure


class CorrectionImpact:
    """Use bounded live Wiki roles, not raw retired records, to determine dependencies."""

    def __init__(self,book,projection,anchors,check):
        self.book = book
        self.view = projection
        self.parts = defaultdict(list)
        self.anchors = defaultdict(list)
        self.spaces = defaultdict(set)
        self.block_ids = set()
        checked = set()
        for j,block in enumerate(projection.graph.collection(kind="wiki_block")):
            if not j%16:
                check()
            draft = projection.draft(block["id"])
            ensure(draft and draft["edition"]==book.source["edition"] and
                   draft["state"]=="machine_draft" and not draft["publication_eligible"] and
                   not draft["retrieval_eligible"],"unavailable")
            self.block_ids.add(block["id"])
            for node,src in draft["sources"].items():
                for role,edge in src["roles"].items():
                    ref = book.evidence(edge["spans"])
                    uid = ref["id"]
                    ensure(edge["evidence"]==uid and book.verify(ref)==edge["segments"],"stale_text")
                    for n,a,b in edge["spans"]:
                        self.parts[n].append((a,b,uid,block["id"],node==draft["focus"],role))
                    for stamp in edge["page_sources"]:
                        n = stamp["page_number"]
                        ensure(stamp["page_hash"]==book.pages[n-1].checksum,"page_hash")
                        self.spaces[n].add(stamp["id"])
                    for key,x,y in edge["parts"]:
                        n,lo,hi,checksum = anchors[key]
                        ensure(lo<=x<y<=hi and any(p==n and a<=x<y<=b for p,a,b in edge["spans"]),
                               "anchor_gap")
                        if key not in checked:
                            checked.add(key)
                            ensure(digest(book.pages[n-1].text[lo:hi])==checksum,"anchor_changed")
                            self.anchors[n].append((lo,hi,key))

    def inspect(self,selection):
        """Exact used ranges vs an entire anchor vs a page witness. A preview cannot authorize edits."""
        self.book.verify(selection)
        refs,anchors,whitespace,pages = set(),set(),set(),set()
        focus,linked,roles = set(),set(),set()
        for s in selection["segments"]:
            n,start,stop = s["page_number"],s["start"],s["end"]
            pages.add(s["page_id"])
            whitespace.update(self.spaces.get(n,()))
            for lo,hi,uid,block,direct,role in self.parts.get(n,()):
                if start<hi and lo<stop:
                    refs.add(uid)
                    roles.add(role)
                    (focus if direct else linked).add(block)
            anchors.update(k for lo,hi,k in self.anchors.get(n,()) if start<hi and lo<stop)
        affected = focus|linked
        ensure(affected==self.view.graph.affected(refs)&self.block_ids,"missing_dependency")
        held = set(affected)
        for k in anchors|whitespace:
            held.update(self.view.backlinks(k))
        page_hold = {b for p in pages for b in self.view.backlinks(p)}
        ensure(held<=page_hold<=self.block_ids,"broken_scope")
        return dict(selection=selection["id"],stamp=self.book.snapshot,roles=sorted(roles),
                    direct=sorted(focus),via=sorted(linked-focus),overlap=sorted(affected),
                    references=sorted(refs),anchors=sorted(anchors),witnesses=sorted(whitespace),
                    recheck=sorted(held),page=sorted(page_hold),state="preview_only")

    def summary(self,selection,block):
        report = self.inspect(selection)
        ensure(block in report["overlap"],"not_in_draft")
        return dict(own=len(report["direct"]),related=len(report["via"]),
                    literal=len(report["overlap"]),recheck=len(report["recheck"]),
                    page=len(report["page"]))

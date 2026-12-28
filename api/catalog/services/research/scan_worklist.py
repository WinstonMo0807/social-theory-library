"""Page-level worklist for authorized draft review. A single block can serve multiple readings."""
from collections import Counter, defaultdict

from ..academic_reading import digest, ensure
from .book_review import ROLES
from .scan_excerpts import STATES

STATUS = "scan-worklist.status.jsonl"
VERSION = "scan-worklist-1"


class ScanWorklist:
    """Ephemeral. Bind locators and selected uses to the current edition before adding them."""
    def __init__(self):
        self.pages = {}
        self.sentences = {}
        self.uses = {}

    def add(self, row, snap, image):
        pid, mid, part = row["page_id"],row["ref"],row["part"]
        ensure(row["state"]=="block_hint" and row["source"]==snap.text_source=="ocr"
               and row["blocks"] and not row["visual_confirmation"] and not row["character_positions"]
               and row["semantic_acceptance"] is None and pid==str(snap.pk) and row["page"]==snap.page_number
               and row["block_digest"]==digest(snap.blocks) and row["geometry"]==digest(snap.geometry),
               "wrong_scan")
        if image is not None:
            ensure(image["snapshot"]==row["snapshot"] and image["page"]==pid
                   and image["content"]==snap.content_hash and image["layout"]==digest([snap.blocks,snap.geometry])
                   and image["approved"] is False and image["visual_review"] is None
                   and image["states"].keys()=={b["id"] for b in snap.blocks}
                   and set(image["states"].values())<=STATES, "wrong_witness")
        pointer = dict(snapshot=row["snapshot"],revision=str(snap.document_revision_id),page=pid,
                       number=snap.page_number,checksum=snap.content_hash,layout=digest([snap.blocks,snap.geometry]),
                       witness=digest(image) if image is not None else None)
        source, cells = self.pages.setdefault(pid,(pointer,{}))
        ensure(source==pointer and (mid,part) not in self.sentences,"conflicting_page")
        ids = set()
        available = {b["id"] for b in snap.blocks}
        ensure(len(available)==len(snap.blocks),"duplicate_id")
        for block in row["blocks"]:
            bid = block["id"]
            ensure(bid in available and bid not in ids,"wrong_block")
            ids.add(bid)
            state = image["states"][bid] if image is not None else "unchecked"
            cell = cells.setdefault(bid,dict(observation=state,parents={},uses=set()))
            ensure(mid not in cell["parents"] and cell["observation"]==state, "duplicate_parent")
            cell["parents"][mid] = part
        self.sentences[mid,part] = pid,ids

    def cite(self, uid, role, rid, mid, selections):
        """A selected excerpt may cover only a subset of its source sentence on each page."""
        ensure(role in ROLES and selections,"invalid_use")
        locations = set()
        for j,kind,payload in selections:
            ensure(kind in {"scan","layer"} and type(j) is int and j>=0 and payload,"bad_piece")
            if kind=="layer":
                ensure((mid,j) not in self.sentences,"changed_kind")
                continue
            ensure((mid,j) in self.sentences,"missing_parent")
            pid,known = self.sentences[mid,j]
            ensure(isinstance(payload,list) and len(set(payload))==len(payload) and set(payload)<=known,
                   "outside_sentence")
            locations.update((pid,bid) for bid in payload)
        if locations:
            use = (uid,role,rid,mid)
            ensure(use not in self.uses,"duplicate_use")
            self.uses[use] = sorted(locations)
            for pid,bid in locations:
                self.pages[pid][1][bid]["uses"].add(use)

    def export(self):
        """One page visit, one row per block. No page visit can approve an academic interpretation."""
        groups = []
        for pid,(address,cells) in self.pages.items():
            blocks = {}
            for bid,cell in sorted(cells.items()):
                blocks[bid] = dict(observation=cell["observation"],parents=dict(cell["parents"]),
                                   uses=[list(u) for u in sorted(cell["uses"])])
            uses = {u for cell in cells.values() for u in cell["uses"]}
            groups.append(dict(**address,blocks=blocks,uses=len(uses),drafts=len({u[0] for u in uses}),
                               visual_review=None,academic_acceptance=None))
        return sorted(groups,key=lambda g:(-g["drafts"],-g["uses"],g["revision"],g["number"],g["page"]))

    def verify_priority(self, checks):
        """Recompute the original narrow cohort by sentence, not every other block on those pages."""
        cases = checks["cases"].keys()
        all_states, selected, uses = Counter(),Counter(),set()
        for _,cells in self.pages.values():
            for cell in cells.values():
                if cases.isdisjoint(cell["parents"]):
                    continue
                state = cell["observation"]
                ensure(state in STATES,"missing_observation")
                all_states[state] += 1
                matched = {u for u in cell["uses"] if u[3] in cases}
                if matched:
                    selected[state] += 1
                    uses.update(matched)
        ensure(dict(all_states)==checks["all_states"] and dict(selected)==checks["selected_states"]
               and sum(selected.values())==checks["counts"]["selected"],"changed_priority")
        return dict(scan_uses=len(uses),blocks=sum(all_states.values()),cited_blocks=sum(selected.values()))

    def counts(self):
        states,selected = Counter(),Counter()
        roles = defaultdict(set)
        draft_ids = set()
        total = shared = differing = 0
        for _,cells in self.pages.values():
            for cell in cells.values():
                state,uses = cell["observation"],cell["uses"]
                states[state] += 1
                if uses:
                    selected[state] += 1
                    total += len(uses)
                    shared += int(len({u[0] for u in uses})>1)
                    differing += int(len({u[1] for u in uses})>1)
                    for uid,role,rid,_ in uses:
                        roles[rid].add(role)
                        draft_ids.add(uid)
        return dict(pages=len(self.pages),sentences=len({mid for mid,j in self.sentences}),
                    uses=len(self.uses),excerpts=len(roles),drafts=len(draft_ids),
                    multi_role_excerpts=sum(len(r)>1 for r in roles.values()),
                    cited_pages=sum(any(c["uses"] for c in cells.values()) for _,cells in self.pages.values()),
                    prior_pages=sum(source["witness"] is not None for source,_ in self.pages.values()),
                    multi_role_blocks=differing,block_uses=total,shared_blocks=shared,blocks=sum(states.values()),
                    cited_blocks=sum(selected.values()),states=dict(states),cited_states=dict(selected))

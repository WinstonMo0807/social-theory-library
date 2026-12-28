"""Join a verified Standard edition to an authorized, current editor's working view.

The reference graph is reconstructed in memory. Its two directions disappear
together. A chunk is a way to navigate a source, never the identity of a claim.
"""
from collections import defaultdict
from uuid import UUID, uuid5

from ..academic_reading import digest, ensure
from .edition_live import rowkey


def read_window(row, source, kb, anchors):
    """Extract only what a draft needs from an already checked live chunk."""
    meta = row["metadata"]
    p = meta["Evidence"]
    anchor = p["Anchor"]
    doc = str(uuid5(UUID(kb), source["Document"]))
    ensure(meta["Source"] == source and row["knowledge_base_id"] == kb and
           row["knowledge_id"] == doc and row["id"] == rowkey(doc, p["Window"]) and
           row["is_enabled"] is True and row["index_status"] == "ready" and
           row["content_revision"] == 0 and row["chunk_type"] == "text" and
           0 <= p["Ordinal"] == row["chunk_index"] < source["Count"], "wrong_document")
    if anchor not in anchors:
        return None
    n, a, b, check = anchors[anchor]
    content = row["content"]
    seg, = p["Segments"]
    ensure([seg["Page"], seg["Start"], seg["End"]] == [n, a, b] and
           0 <= a < b and len(content) == b - a and
           digest(content) == row["content_hash"] == check == p["Checksum"] == seg["Checksum"] and
           row["source_locators"] == [dict(type="pdf", mapping="exact", source_id=anchor,
                                           source_hash=source["FileHash"], page=n, quote=content)],
           "wrong_anchor")
    return anchor, (n, a, b, content)


def recut(role, slices, book):
    """Use fragments returned by Standard. Only recorded blank gaps may come from STL pages."""
    events = defaultdict(list)
    for anchor, left, right in role["parts"]:
        n, start, end, text = slices[anchor]
        ensure(start <= left < right <= end, "range_outside")
        events[n].append((left, right, text[left-start:right-start]))
    for stamp in role["page_sources"]:
        n, a, b = stamp["page_number"], stamp["start"], stamp["end"]
        ensure(0 < n <= len(book.pages), "page_not_found")
        page = book.pages[n-1]
        text = page.text[a:b]
        ensure(0 <= a < b <= len(page.text) and text.isspace() and
               stamp["kind"] == "revision_page_whitespace" and stamp["revision"] == book.source["rev"] and
               stamp["page_id"] == page.key and stamp["page_hash"] == page.checksum == digest(page.text) and
               stamp["checksum"] == digest(text) and
               stamp["id"] == digest({k:v for k,v in stamp.items() if k != "id"}), "invalid_supplement")
        events[n].append((a, b, text))
    lines = []
    for n, a, b in role["spans"]:
        cursor = a
        text = []
        for x, y, value in sorted(e for e in events[n] if a <= e[0] < b):
            ensure(x == cursor < y <= b and len(value) == y-x, "gap_or_overlap")
            events[n].remove((x, y, value))
            text.append(value)
            cursor = y
        ensure(cursor == b, "incomplete")
        lines.append("".join(text))
    ref = book.evidence(role["spans"])
    ensure(not any(events.values()) and ref["id"] == role["evidence"] and
           lines == role["segments"] == book.verify(ref), "evidence_moved")


class WorkingLinks:
    """One local, immutable snapshot. Rebuild on source change or permission loss."""

    def __init__(self, book, source, kb, bindings, authorize):
        src = book.source
        ensure(all(source[k] == src[v] for k, v in (
            ("Work", "work"), ("Edition", "edition"), ("Asset", "asset"),
            ("Revision", "rev"), ("Publication", "revision"), ("Access", "access"),
            ("TextHash", "text_hash"), ("FileHash", "asset_hash"))), "changed_source")
        self.check = authorize
        self.check()
        self.book, self.source, self.kb = book, source, kb
        self.bindings = bindings
        self.slices = {}
        self.ordinal = set()
        self.by_anchor = defaultdict(set)
        self.by_block = {}
        self.reverse = defaultdict(set)

    def add(self, row):
        n = row["chunk_index"]
        ensure(type(n) is int and n not in self.ordinal and not self.by_block, "duplicate_window")
        result = read_window(row, self.source, self.kb, self.bindings)
        self.ordinal.add(n)
        if result:
            anchor, section = result
            ensure(self.slices.setdefault(anchor, section) == section, "ambiguous")
            self.by_anchor[anchor].add(row["id"])

    def attach(self, note):
        key = note["id"]
        ensure(len(self.ordinal) == self.source["Count"] and key not in self.by_block and
               note["state"] == "machine_draft" and note["review_required"] is True and
               note["edition"] == self.source["Edition"] and note["focus"] in note["sources"] and
               all(note[k] is False for k in ("speaker_verified", "publication_eligible",
                                               "retrieval_eligible", "can_reuse_as_source")), "wrong_draft")
        required = set()
        for frame in note["sources"].values():
            ensure(frame["roles"], "empty_roles")
            for role in frame["roles"].values():
                recut(role, self.slices, self.book)
                required.update(k for k, _, _ in role["parts"])
        ensure(required and required == set(note["links"]), "missing_link")
        links = {window for anchor in required for window in self.by_anchor[anchor]}
        self.by_block[key] = links
        for window in links:
            self.reverse[window].add(key)

    def neighbors(self, *, note=None, chunk=None):
        self.check()
        ensure((note is None) != (chunk is None), "one_endpoint_required")
        links = self.by_block.get(note, ()) if note is not None else self.reverse.get(chunk, ())
        return sorted(links)

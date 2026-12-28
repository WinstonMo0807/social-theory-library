"""Compare retained original and corrected characters without moving anyone's references."""
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..academic_reading import digest, ensure
from .correction_history import envelope


@dataclass(frozen=True)
class Change:
    before: tuple
    after: tuple
    whitespace: bool
    coarse: bool = False

    def touches(self, start, stop, *, old=True):
        """An insertion inside a quote changes it. At the edge it only affects context."""
        a, b = self.before if old else self.after
        return start < b and a < stop

    def context(self, text, radius=32):
        """The current passage to reread, including BOTH shores of a deletion where possible."""
        a, b = self.after
        ensure(type(radius) is int and 0 < radius <= 240 and 0 <= a <= b <= len(text), "bad_context")
        return max(0, a-radius), min(len(text), b+radius)


def changes(old, new):
    """Read edits as comparison hints, never an editorial judgment or automatic rebasing."""
    entire = envelope(old, new)
    # SequenceMatcher can be quadratic on repeated OCR. Defer fine alignment on long pages.
    coarse = len(old)*len(new) > 4_000_000
    if coarse:
        ranges = [(entire.start, entire.old_stop, entire.start, entire.new_stop)]
    else:
        ranges = [(a,b,x,y) for op,a,b,x,y in
                  SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if op != "equal"]
    edits = []
    i = j = 0
    for a,b,x,y in ranges:
        ensure(old[i:a] == new[j:x] and old[a:b] != new[x:y], "invalid_cut")
        edits.append(Change((a,b), (x,y), not (old[a:b]+new[x:y]).strip(), coarse))
        i, j = b, y
    ensure(edits and old[i:] == new[j:], "incomplete_cut")
    return tuple(edits)


def impacted(text, spans, edits, *, old):
    """Validate the exact source of each retained span, independent of search normalization."""
    out = []
    seen = set()
    for key, a, b, exact in spans:
        ensure(key and key not in seen and 0 <= a < b <= len(text) and exact == text[a:b], "stale_span")
        seen.add(key)
        related = tuple(i for i, edit in enumerate(edits) if edit.touches(a, b, old=old))
        out.append(dict(key=key, start=a, stop=b, literal=digest(exact), changes=related,
                        nonspace=any(not edits[i].whitespace for i in related)))
    return out


def retained(revision, n, text):
    from catalog.models import EvidenceSpan
    from ..document_intelligence import _evidence_content_hash
    rows = EvidenceSpan.objects.filter(document_revision=revision, page_number=n,
        is_stale=False).select_related("page", "passage").order_by("start_offset","end_offset","pk")
    spans = []
    for row in rows:
        p = row.passage
        ensure(p and row.page.index == n and row.page.asset_id == revision.asset_id and
               row.page.text == text and p.page_id == row.page_id and
               (row.start_offset,row.end_offset) == (p.start_offset,p.end_offset) and
               row.original_text == p.text and row.normalized_text == p.normalized_text and
               row.content_hash == _evidence_content_hash(p), "unverified_passage")
        spans.append((str(row.pk),row.start_offset,row.end_offset,row.original_text))
    return spans


def inspect(row, book, user, check):
    """For an adopted edit only. Caller rechecks access before displaying or sending anything."""
    from .correction_history import adopted
    from catalog.models import DocumentRevision, ClaimEvidence, KnowledgeBlockDependency, KnowledgeLegacyMapping
    report = adopted(row,book,user,check)
    n = report["page"]
    edits = changes(row.original_text,row.text)
    active = DocumentRevision.objects.get(pk=book.source["rev"])
    groups = {}
    for name,revision,text in (("before",row.document_revision,row.original_text),("after",active,row.text)):
        check()
        spans = retained(revision,n,text)
        groups[name] = impacted(text,spans,edits,old=name=="before")
    touched = [r["key"] for r in groups["before"] if r["changes"]]
    links = ClaimEvidence.objects.filter(evidence_span_id__in=touched).count()
    anchors = KnowledgeLegacyMapping.objects.filter(source_type="evidence_span",source_id__in=touched,
                                                    target_type="anchor").values("target_id")
    blocks = KnowledgeBlockDependency.objects.filter(source_type="anchor",source_id__in=anchors).count()
    check()
    return dict(report=report, edits=edits, before=groups["before"], after=groups["after"],
                prior_claim_links=links, prior_span_dependencies=blocks)


def samples(edits, text, limit=3):
    """Prefer non-blank changes. Show each overlapping piece of context once."""
    ensure(type(limit) is int and 0 < limit <= 8, "bad_limit")
    selected = []
    for edit in sorted(edits, key=lambda e:(e.whitespace,e.after)):
        a,b = edit.context(text)
        if b-a > 240:
            b = a+240
        if a < b and not any(a < y and x < b for _,x,y in selected):
            selected.append((edit,a,b))
            if len(selected) == limit:
                break
    return selected

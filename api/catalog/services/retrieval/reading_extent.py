"""Side-by-side source extents. A punctuation span is not a semantic continuation."""
from ..academic_reading import digest, ensure
from ..intelligence_sentence_reading import sentence_rows


def page_excerpt(page, revision, focus):
    """Cover the exact local focus, never replace its identity or cross a physical page."""
    uid, spans = focus
    ensure(len(spans) == 1 and str(page.document_revision_id) == revision
           and page.content_hash == digest(page.text), "stale_page")
    n, a, b = spans[0]
    ensure(page.page_number == n and 0 <= a < b <= len(page.text), "outside_page")

    def identify(start, end):
        return digest([revision, [(str(page.pk), start, end, digest(page.text[start:end]))]])

    ensure(identify(a, b) == uid, "focus_changed")
    overlaps = [s for s in sentence_rows([(n, page.text)]) if s.start < b and a < s.end]
    ensure(overlaps and overlaps[0].start <= a and overlaps[-1].end >= b, "missing_unit")
    x, y = overlaps[0].start, overlaps[-1].end
    return [identify(x, y), [[n, x, y]]]


def extension(page, revision, row):
    """Show another segmentation only if it adds source text beyond the bounded context."""
    point = row["roles"]["naming" if row["term"] else "proposition"]
    extra = page_excerpt(page, revision, point)
    n, x, y = extra[1][0]
    for i, a, b in row["roles"]["context"][1]:
        if i == n:
            if page.text[x:a].strip() or page.text[b:y].strip():
                return extra
            return None
    raise ValueError("unanchored_context")

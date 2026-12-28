"""Physical full-text survey, independent of ranked retrieval and editorial decisions."""
import heapq

from ..academic_reading import ensure, digest

VERSION = "page-survey-1"


def normalized(text, spacing):
    return "".join(text.split()) if spacing == "ignore_space" else text


def needles(terms, spacing):
    ensure(spacing in ("exact", "ignore_space") and type(terms) is list and 1 <= len(terms) <= 12
           and all(type(t) is str and t.strip() and "\0" not in t and len(t) <= 4096 for t in terms),
           "bad_terms")
    words = tuple(normalized(t, spacing) for t in terms)
    ensure(len(set(words)) == len(words), "duplicate_search_form")
    return words


def plan(principal, items, question, terms, spacing):
    ensure(principal and items and type(question) is str and question.strip()
           and len(question) <= 512 and "\0" not in question, "missing_question")
    needles(terms, spacing)
    return digest([VERSION, principal, items, question, terms, spacing])


def positions(buf, boundary, term, word):
    # Only hits ending in the new page. Advance by a single code point for overlaps.
    i = buf.find(word, max(0, boundary - len(word) + 1))
    while i >= 0:
        yield i + len(word), i, term
        i = buf.find(word, i + 1)


def locate(book, terms, spacing, check):
    """One pass, retaining at most the longest prefix between adjacent pages.

    Return compact (term, first page, start, last page, end-exclusive) coordinates.
    Raw substrings and the research question never enter the progress store.
    """
    words = needles(terms, spacing)
    keep = max(map(len, words)) - 1
    tail, origin = "", []
    for page in book.pages:
        check()
        if not page.text.strip():
            tail, origin = "", []
            continue
        boundary = len(tail)
        current = normalized(page.text, spacing)
        raw = (range(len(current)) if spacing == "exact" else
               [i for i, ch in enumerate(page.text) if not ch.isspace()])
        buf = tail + current
        streams = [positions(buf, boundary, i, w) for i, w in enumerate(words)]
        for j, (end, start, term) in enumerate(heapq.merge(*streams)):
            if j % 512 == 0:
                check()
            first, a = origin[start] if start < boundary else (page.number, raw[start - boundary])
            ensure(page.number - first < 100, "span_limit")
            yield term, first, a, page.number, raw[end - boundary - 1] + 1
        if keep:
            tail = buf[-keep:]
            origin = (origin + [(page.number, i) for i in raw[-keep:]])[-keep:]


def proof(book, terms, spacing, position):
    term, first, a, last, b = position
    ensure(0 <= term < len(terms) and 1 <= first <= last <= len(book.pages)
           and last - first < 100, "invalid_position")
    pieces = []
    for n in range(first, last + 1):
        page = book.pages[n - 1]
        ensure(page.text.strip(), "blank_page")
        pieces.append((n, a if n == first else 0, b if n == last else len(page.text)))
    ref = book.evidence(pieces)
    raw = "".join(book.verify(ref))
    ensure(normalized(raw, spacing) == normalized(terms[term], spacing), "survey_mismatch")
    return ref

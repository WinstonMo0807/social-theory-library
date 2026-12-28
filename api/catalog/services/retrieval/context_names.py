"""Find exact quoted names adjacent to a naming expression, without assigning a sense."""
import re
from ..academic_reading import digest, ensure


QUOTES = {"“": "”", "「": "」", "『": "』", "‘": "’", '"': '"'}
QUOTED = re.compile(r"""([“「『‘"])([^“”「」『』‘’"\n，,；;。！？!?：:]{2,48})([”」』’"])""")
LEFT = re.compile(r"(所谓|所謂|本文所说的|这里所说的|本文所指的|称之为|稱之為|可称为|称为|稱為|定义为|定義為|"
                  r"译作|译为|譯為|称作|叫做|\bcalled|\bknown as|\bdefinition of|\bby)[ \t]*\Z", re.I)
RIGHT = re.compile(r"[ \t]*(一词是指|一詞是指|一词指的是|的定义是|的定義是|的含义是|概念是指|是指|意指|指的是|"
                   r"refers? to\b|is defined as\b|means\b|I mean\b)", re.I)


def names(text):
    for match in QUOTED.finditer(text):
        opener, name, closer = match.groups()
        if QUOTES[opener] != closer or name != name.strip() or not any(c.isalpha() for c in name):
            continue
        a, b = match.span(2)
        left = LEFT.search(text, max(0, match.start()-40), match.start())
        right = RIGHT.match(text, match.end())
        # In English "by" is a common attribution marker. Require the complete construction.
        if left and left[1].casefold() == "by" and not (right and right[1].casefold() == "i mean"):
            left = None
        if right and right[1].casefold() == "i mean" and not (left and left[1].casefold() == "by"):
            right = None
        if not left and not right:
            continue
        start = left.start() if left else match.start()
        end = right.end() if right else match.end()
        yield [start, end, a, b, digest(name)]


def catalog(book, check):
    entries = []
    for page in book.pages:
        if page.number % 32 == 1:
            check()
        hits = []
        for start, end, a, b, key in names(page.text):
            phrase = book.evidence([(page.number, start, end)])
            term = book.evidence([(page.number, a, b)])
            book.verify(phrase)
            word, = book.verify(term)
            ensure(key == digest(word), "changed_term")
            hits.append([start, end, a, b, key, phrase["id"], term["id"]])
        if hits:
            entries.append([page.number, page.key, page.checksum, hits])
    return dict(source=book.source, pages=entries, state="unreviewed_wording")


def verify(item, page, revision):
    """Recompute the raw pattern and both proof IDs, never just a normalized match."""
    start, end, a, b, key, phrase, term = item
    ensure([start, end, a, b, key] in names(page.text), "stale_pattern")
    for l, r, expected in ((start, end, phrase), (a, b, term)):
        ensure(digest([revision, [(str(page.pk), l, r, digest(page.text[l:r]))]]) == expected, "changed_ref")
    return page.text[a:b]

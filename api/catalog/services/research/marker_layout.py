"""Whitespace-only near matches for manual review. Never certify a model quote."""
from ..academic_reading import digest,ensure
from . import reading_markers as marks

VERSION = "marker-layout-1"


def boundaries(text):
    """Index interior whitespace by the count of nonspace codepoints before it."""
    positions = {}
    n = 0
    for char in text:
        if char.isspace():
            positions[n] = positions.get(n,"")+char
        else:
            n+=1
    return positions


def permitted(original,proposed):
    # Do not repair English token boundaries, digits, punctuation or paragraph breaks.
    bare = marks.origin.compact(original)
    if not bare or bare!=marks.origin.compact(proposed) or original==proposed:
        return False
    one,two = boundaries(original),boundaries(proposed)
    def han(c):
        return "\u3400"<=c<="\u9fff"
    for n in one.keys()|two.keys():
        a,b = one.get(n,""),two.get(n,"")
        if a==b:
            continue
        if not (0<n<len(bare) and han(bare[n-1]) and han(bare[n])):
            return False
        for gap in (a,b):
            if gap.count("\n")>1 or any(c not in " \u3000\t\n\r" for c in gap):
                return False
    return True


def hints(book,record,answer,*,withdrawn=()):
    req,refs,deps = marks.prepare(book,record,withdrawn=withdrawn)
    result = marks.bind(book,record,answer,withdrawn=withdrawn)
    data = marks.decode(req,record["source"]["model"],answer)
    deps.update([result["id"],*result["dependencies"],*result["markers"]])
    possible = {}
    rejected = 0
    for name,kind in marks.FIELDS.items():
        for word in data[name]:
            state,ref = marks.origin.locate(book,word,refs)
            if state!="unique":
                continue
            original = "".join(book.verify(ref))
            if word==original:
                continue
            if not permitted(original,word):
                rejected+=1
                continue
            uid = digest([VERSION,kind,ref["id"]])
            deps.update([uid,ref["id"]])
            possible[uid] = dict(kind=kind,ref=ref)
    data = dict(version=VERSION,original=result["id"],hints=possible,rejected=rejected,
                state="layout_check",approval="unreviewed",speaker_verified=False,
                retrieval_eligible=False,publication_eligible=False,dependencies=sorted(deps))
    ensure(deps.isdisjoint(withdrawn) and digest(data) not in withdrawn,"withdrawn")
    return dict(data,id=digest(data))

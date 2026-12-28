"""Supplemental reading of an exact spelling. No inference about concepts or speakers."""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import context_names


def quoted_terms(question):
    return list(dict.fromkeys(name for opening, name, closing in context_names.QUOTED.findall(question)
                              if context_names.QUOTES[opening] == closing and name == name.strip()
                              and any(c.isalpha() for c in name)))


def frames(question, allowed, read, check):
    terms = {digest(word): word for word in quoted_terms(question)}
    if not terms:
        return
    # Do not consult postings, statistics or works outside the requested scope.
    groups = defaultdict(list)
    for ed, item in sorted(allowed.items()):
        check()
        part = read(ed)
        ensure(ed == item["edition"] and part["state"] == "unreviewed_wording"
               and all(part["source"][k] == item[k] for k in
                       ("work", "edition", "asset", "rev", "revision", "scope", "access")), "stale_source")
        for number, uid, checksum, hits in part["pages"]:
            for hit in hits:
                if hit[4] in terms:
                    groups[ed].append((item, number, uid, checksum, hit, terms[hit[4]]))
    for i in range(max(map(len, groups.values()), default=0)):
        for rows in groups.values():
            if i < len(rows):
                yield rows[i]


def bind(frame, page):
    item, n, uid, checksum, hit, name = frame
    ensure(str(page.pk) == uid and str(page.document_revision_id) == item["rev"]
           and page.page_number == n and digest(page.text) == checksum == page.content_hash
           and context_names.verify(hit, page, item["rev"]) == name, "changed_naming")
    return page.text[hit[0]:hit[1]]


def covering(frame, refs):
    """Prefer more available context on both sides on the same physical page."""
    item, n, _, _, hit, _ = frame
    start, end = hit[:2]
    choices = []
    for doc, ref in refs.items():
        ensure((ref["edition"], ref["revision"], ref["asset"]) ==
               (item["edition"], item["rev"], item["asset"]), "foreign_result")
        for segment in ref["segments"]:
            a, b = segment["start"], segment["end"]
            if segment["page_number"] == n and a <= start < end <= b:
                choices.append((-min(start-a, b-end), a-b, doc))
    return min(choices)[2] if choices else None


def supplement(ranked, leads):
    direct = list(dict.fromkeys(leads))[:4]
    ordered = list(dict.fromkeys(direct + ranked))[:20]
    return dict(direct=direct, ordered=ordered, displaced=[k for k in ranked if k not in ordered],
                added=[k for k in direct if k not in ranked])

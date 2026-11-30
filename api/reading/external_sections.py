"""Read an independently located introduction from the currently published edition."""
import math
import re
from bisect import bisect_left, bisect_right
from collections import Counter

from catalog.services.knowledge_sources import digest
from catalog.services.retrieval.answer import _dated_signature
from catalog.services.retrieval.author_scope import (
    named_foreword_author, named_foreword_sections, titled_section_sources,
)
from catalog.services.retrieval.section_recall import requested_roles, section_observations, terms


def observed_section(question, editions):
    """Require one printed section. A translated title or byline needs a witness in this edition."""
    editions = list(editions)
    roles = requested_roles(question)
    if len(roles) != 1 or not editions:
        return None
    by_revision = {str(a.edition.active_catalog_revision.document_revision_id): a for a in editions}
    observations = section_observations(list(by_revision), roles)
    intervals = {}
    for revision, indexed in observations.items():
        for fact in indexed.values():
            key = (revision, fact["page"], fact["last_page"])
            intervals[key] = fact
    if named_foreword_author(question):
        confirmed = named_foreword_sections(question, intervals, {}, _dated_signature)
        intervals = {k: {**intervals[k], "author": proof} for k, proof in confirmed.items()}
    choices = []
    for (rev, first, last), fact in intervals.items():
        asset = by_revision[rev]
        title = (asset.edition.active_catalog_revision.snapshot.get("work") or {}).get("title", "")
        record = {"source_work": title, "locator": {"document_revision_id": rev},
                  "source_section": {"first_page": first}}
        matched = titled_section_sources(question, [record], {})
        if matched:
            choices.append((asset, first, last, {**fact, **matched[0]["source_section"]}))
    return choices[0] if len(choices) == 1 else None


def section_leads(question, match, limit, visible_pages, excerpt, *, indexed=None):
    asset, first, last, fact = match
    revision = asset.edition.active_catalog_revision.document_revision_id
    page_set = visible_pages.filter(document_revision_id=revision)
    selected = page_set.filter(page_number__in=(first, last)) if indexed else page_set.filter(page_number__range=(first, last))
    rows = list(selected.order_by("page_number"))
    expected = sorted({first, last}) if indexed else list(range(first, last + 1))
    if (not rows or [p.page_number for p in rows] != expected
            or any(digest(p.text) != p.content_hash for p in rows)
            or rows[0].content_hash != fact["page_sha256"]):
        return None
    context = section_identity(question, fact, rows[0], rows[-1], page_set, excerpt)
    if context is None:
        return None
    if indexed:
        return {**indexed, **context}
    # Overlapping short passages leave room for a qualification immediately after a claim.
    windows = []
    df = Counter()
    query = terms(question)
    for page in rows:
        for left in range(0, len(page.text), 180):
            right = min(left + 360, len(page.text))
            features = terms(page.text[left:right])
            overlap = query.keys() & features.keys()
            if not overlap:
                continue
            df.update(overlap)
            windows.append((page, left, right, features))
    if not windows:
        return None
    def score(window):
        return sum((1+math.log1p(len(windows)/df[word])) * min(window[3][word], 2)
                   for word in query.keys() & window[3].keys())
    found = []
    for p, lo, hi, _ in sorted(windows, key=score, reverse=True):
        previous = next((i for i, hit in enumerate(found) if hit["page"] == p.page_number
                         and lo < hit["end"] and hit["start"] < hi), None)
        if previous is None:
            if len(found) < limit:
                found.append(excerpt(p, lo, hi))
        else:
            hit = found[previous]
            a, b = min(lo, hit["start"]), max(hi, hit["end"])
            if b-a <= 720 and (a, b) != (hit["start"], hit["end"]):
                found[previous] = excerpt(p, a, b)
    # Include the whole sentence at a window edge when nearby punctuation identifies it.
    from catalog.services.intelligence_sentence_reading import END
    by_page = {page.page_number: page for page in rows}
    for i, hit in enumerate(found):
        page = by_page[hit["page"]]
        breaks = [0, *(mark.end() for mark in END.finditer(page.text)), len(page.text)]
        left = breaks[bisect_right(breaks, hit["start"])-1]
        right = breaks[bisect_left(breaks, hit["end"])]
        lo = left if hit["start"] - left <= 160 else hit["start"]
        hi = right if right - hit["end"] <= 160 else hit["end"]
        if (lo, hi) != (hit["start"], hit["end"]):
            found[i] = excerpt(page, lo, hi)
    return {"passages": found, **context, "retrieval_sufficient": False, "match": "section_passages",
            "guidance": "请用正文回答观点问题。提到序言作者时请引用落款。遇到转述，请写明观察者和转述者。"}

def section_identity(question, fact, first_page, last_page, page_set, excerpt):
    """Separate the printed section byline from speakers appearing inside its text."""
    def context_reference(purpose, page, start, end):
        return {"purpose": purpose, **excerpt(page, start, end)}

    context = [context_reference("heading", first_page, fact["start"], fact["end"])]
    # Readers can separately cite how the writer introduces the work or its author.
    # Skip whitespace without stepping past this edition's signed page boundary.
    start = fact["end"]
    while start < len(first_page.text) and first_page.text[start].isspace():
        start += 1
    if start < len(first_page.text):
        context.append(context_reference("opening", first_page, start, min(start + 480, len(first_page.text))))
    byline = {}
    signature = _dated_signature(last_page.text)
    if signature:
        start = last_page.text.rfind(signature)
        if start >= 0:
            context.append(context_reference("signature", last_page, start, min(len(last_page.text), start+120)))
            byline = {"as_printed": signature, "signature_citation": context[-1]["citation"]}
    if witness := fact.get("title_attestation"):
        p = page_set.filter(page_number=witness["page"]).first()
        if not p or digest(p.text) != p.content_hash or p.content_hash != witness["page_sha256"]:
            return None
        context.append(context_reference("title_attestation", p, witness["start"], witness["end"]))
    if proof := fact.get("author"):
        p = page_set.filter(page_number=proof["credit_page"]).first()
        if not p or digest(p.text) != p.content_hash or p.content_hash != proof["page_sha256"]:
            return None
        context.append(context_reference("author_credit", p, proof["start"], proof["end"]))
        if not byline or proof["signature"] != signature or proof["signature_page_sha256"] != last_page.content_hash:
            return None
        byline.update(name_in_question=named_foreword_author(question), author_credit_citation=context[-1]["citation"])
    result = {"section_pages": [first_page.page_number, last_page.page_number], "section_context": context}
    if byline:
        result["section_byline"] = byline
    return result

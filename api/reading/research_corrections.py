"""Owner-visible, read-time comparison of an old citation and an adopted correction.

Never rebase a saved reference, infer agreement, or make stale text answer evidence.
"""
from functools import lru_cache
from uuid import UUID

from rest_framework.exceptions import ValidationError

from catalog import models as m
from catalog.services.research.correction_chain import (
    Ineligible, documents as _documents, page, require as _require,
)
from catalog.services.knowledge_sources import digest
from catalog.services.retrieval.citation_changes import changes
from . import research


def _source(ref):
    _require(isinstance(ref,dict) and ref.get("content_hash") and type(ref.get("pdf_page")) is int)
    return tuple(UUID(str(ref[key])) for key in ("work_id","edition_id","asset_id","document_revision_id"))


def _pages(source, documents, number):
    earlier = set()
    original,current = page(source,documents,number,earlier=earlier)
    return original,current,changes(original,current) if original!=current else (),frozenset(earlier)


def _interval(ref, original):
    offset = 0
    text = original
    if ref.get("evidence_span_id"):
        from catalog.services.document_intelligence import _evidence_content_hash
        span = m.EvidenceSpan.objects.select_related("passage","page").filter(
            pk=UUID(str(ref["evidence_span_id"])),is_stale=False,
            document_revision_id=ref["document_revision_id"],page_number=ref["pdf_page"],
            page__asset_id=ref["asset_id"],page__index=ref["pdf_page"]).first()
        _require(span and span.passage and span.passage.page_id==span.page_id
                 and span.page.text==original and 0<=span.start_offset<span.end_offset<=len(original)
                 and (span.start_offset,span.end_offset)==(span.passage.start_offset,span.passage.end_offset)
                 and span.original_text==span.passage.text==original[span.start_offset:span.end_offset]
                 and span.normalized_text==span.passage.normalized_text
                 and _evidence_content_hash(span.passage)==span.content_hash==ref["content_hash"])
        text,offset = span.original_text,span.start_offset
    else:
        _require(digest(text)==ref["content_hash"])
    if "selection_start" not in ref and "selection_end" not in ref:
        _require(text)
        return offset,offset+len(text)
    a,b = ref["selection_start"],ref["selection_end"]
    _require(type(a) is int and type(b) is int and 0<=a<b<=len(text) and b-a<=20000)
    return offset+a,offset+b


def _excerpt(text, interval):
    a,b = interval
    start,stop = max(0,a-24),min(len(text),b+24,a+72)
    return {"range":[a,b],"excerpt":text[start:stop],"excerpt_range":[start,stop],
            "change_truncated": b>stop}


def _part(ref, documents, page):
    original,current,edits,earlier = page
    a,b = _interval(ref, original)
    touched = [e for e in edits if e.touches(a,b)]
    number = ref["pdf_page"]
    result = {"status":"review_revision","prior_revision":str(ref["document_revision_id"]),
              "current_revision":str(documents.revision),"pdf_page":number,"prior_range":[a,b],
              "selection_verified":False,
              "reader_url":f"/reader/{documents.asset}?page={number}&revision={documents.revision}",
              "impact":"selection_changed" if touched else "context_changed" if edits else "page_unchanged",
              "page_changes":len(edits),"intersecting_changes":len(touched)}
    if len(documents.steps)>1:
        count = sum(step.page==number for step in documents.steps)
        result.update(corrections=len(documents.steps),page_corrections=count)
        # A restored selection can coexist with an unrelated change elsewhere.
        # Keep the displayed difference and its counts strictly old vs. current.
        if (count and not edits) or (not touched and any(e.touches(a,b) for e in earlier)):
            result["impact"]="page_needs_review"
    if edits:
        first = min(touched or edits,key=lambda e:(max(0,a-e.before[1],e.before[0]-b),e.before))
        if first.coarse:
            result["impact"]="page_needs_review"
        result["difference"] = {"before":_excerpt(original,first.before),"after":_excerpt(current,first.after),
                                "whitespace_only":first.whitespace,"coarse":first.coarse}
    return result


def comparisons(user, references):
    """Request-local caches only. Reject an entire composite if any member fails."""
    if not user or not user.is_authenticated or not user.is_active:
        return {}
    access = research.access_for(research.citation_reader(user))
    load = lru_cache(maxsize=16)(_pages)
    documents, pending = {}, {}
    for index,raw in enumerate(references):
        try:
            source = _source(raw)
            parts = raw.get("anchors",[raw])
            _require(isinstance(parts,list) and 1<=len(parts)<=20)
            _require(all(_source(p)==source and "anchors" not in p for p in parts))
            if "anchors" in raw:
                _require(raw["content_hash"]==digest("|".join(p["content_hash"] for p in parts))
                         and raw["pdf_page"]==parts[0]["pdf_page"])
            if source not in documents:
                try:
                    documents[source]=_documents(source,access)
                except Ineligible:
                    documents[source]=None
            pair=documents[source]
            _require(pair)
            checked = [_part(p,pair,load(source,pair,p["pdf_page"])) for p in parts]
            pending[index] = source,checked
        except (Ineligible,ValidationError,ValueError,KeyError,TypeError):
            continue
    # Permissions, published revisions and adoption provenance may have
    # changed while earlier pages were being compared.
    confirmed=set()
    for source in {key for key,_ in pending.values()}:
        try:
            if _documents(source,access)==documents[source]:
                confirmed.add(source)
        except Ineligible:
            continue
    return {i:{"status":"review_revision","parts":parts,"implies_agreement":False}
            for i,(source,parts) in pending.items() if source in confirmed}

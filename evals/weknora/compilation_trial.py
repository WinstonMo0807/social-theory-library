"""A–D comparison. Public single-edition, read-only process only. No private user data."""
from collections import defaultdict
from time import monotonic
from unittest.mock import patch

from django.conf import settings
from django.db import connection
from catalog import models
from catalog.services import discovery_projection as projection
from catalog.services.retrieval import compiled_evidence as ce, knowledge_graph, search
from catalog.services.retrieval.deep_pipeline import _query_variants
from catalog.services.retrieval.experience import verified_terms
from catalog.services.retrieval.locators import attach_locators
from catalog.services.retrieval.ranking import seats
from catalog.services.retrieval.weknora import require
import stack_comparison as stack

ARMS = ("A","B","C","D","C_shadow","D_shadow")


def inventory(revision):
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_read_only")
        require(cursor.fetchone()[0] == "on")
    return dict(
        curated=models.ClaimEvidence.objects.filter(curated_claim__status="published",
            evidence_span__document_revision_id=revision, evidence_span__is_stale=False)
            .values("curated_claim_id").distinct().count(),
        active_nonshadow=models.DerivedClaim.objects.filter(document_revision_id=revision,status="active",
                                                            shadow=False).count(),
        assertions=models.Assertion.objects.filter(status="published",sources__document_revision_id=revision,
                    evidence__anchor__document_revision_id=revision).distinct().count(),
        wiki=models.KnowledgePage.objects.filter(status="published").count(),
        lexicon=str(models.QueryLexiconGeneration.objects.get(status="active").pk))


def contains(source, text, span):
    """Require the whole span, matching bytes and revision, never just overlapping page numbers."""
    if (source.access != "public" or source.revision != str(span.document_revision_id)
            or span.is_stale or span.start_offset >= span.end_offset):
        return False
    offset = 0
    for seg in source.segments:
        if (seg["page_number"] == span.page_number and seg["start"] <= span.start_offset
                and span.end_offset <= seg["end"]):
            first = offset + span.start_offset - seg["start"]
            return bool(span.original_text and text[first:first+span.end_offset-span.start_offset]
                        == span.original_text)
        offset += seg["end"] - seg["start"] + 1
    return False


def claim_leads(query, sources, aliases):
    """Only published, fully in-scope original evidence. Never infer agreement from a citation."""
    first = next(iter(sources.values()))[0]
    links = models.ClaimEvidence.objects.filter(curated_claim__status="published",
        curated_claim__work_id=first.work,evidence_span__document_revision_id=first.revision)
    ids = list(links.values_list("curated_claim_id",flat=True).distinct().order_by("curated_claim_id")[:101])
    require(len(ids)<=100)
    groups = defaultdict(list)
    for row in models.ClaimEvidence.objects.filter(curated_claim_id__in=ids).select_related(
            "evidence_span","curated_claim").order_by("sort_order","pk"):
        groups[row.curated_claim_id].append(row)
    candidates = []
    keys = ce.terms(query)
    for cid in ids:
        rows = groups[cid]
        require(rows)
        item = rows[0].curated_claim
        line = item.title+" "+item.proposition
        if item.status != "published" or not (keys & ce.terms(line) or any(t in line for t in aliases)):
            continue
        mapped = [[k for k,(src,text) in sources.items() if contains(src,text,row.evidence_span)]
                  for row in rows]
        if not all(mapped):
            continue
        for row, choices in zip(rows,mapped,strict=True):
            candidates.append((row.role,min(choices)))
    return candidates


def authorized(query, generation, scopes, sources, filters, seeds, check):
    """Run the trusted layers even when there is no published material. No model calls."""
    check()
    require(not getattr(settings,"MAC_KNOWLEDGE_AUXILIARY_ENABLED",False)
            and not getattr(settings,"MAC_INTELLIGENCE_ENABLED",False))
    started = monotonic()
    variants, info = _query_variants(query)
    require(info["status"]=="completed")
    aliases = verified_terms(variants)
    hits = ce.verified_documents(aliases,sources)
    claims = claim_leads(query,sources,aliases)
    c = ce.unique([k for _,k in claims],hits)
    elapsed = round(1000*(monotonic()-started),2)
    check()
    started = monotonic()
    refs = [dict(id=k,source_revision=sources[k][0].source_revision) for k in seeds]
    rows = projection.validate_discovery_results("passages",refs,["public"],filters=filters)
    require({r["id"] for r in rows} == set(seeds))
    aux, meta = knowledge_graph.recall(query,rows,["public"],generation=generation,scopes=scopes,
                                       filters=filters,limit=8)
    if aux:
        require(not meta.get("truncated") and all(
            r["id"] in sources and r["source_revision"]==sources[r["id"]][0].source_revision for r in aux))
        verified = projection.validate_discovery_results("passages",aux,["public"],filters=filters)
        verified = knowledge_graph.revalidate_paths(verified,{r["id"]:r for r in aux},["public"],
                                                   generation=generation,scopes=scopes,filters=filters)
        usable = {r["id"] for r in verified if r.get("paths")}
        require(usable == {r["id"] for r in aux})
    d = ce.unique(c[:4], [r["id"] for r in aux]+c)
    check()
    return c,d,dict(expansions=len(aliases),alias_leads=len(hits),claim_links=len(claims),
                    knowledge_leads=len(aux),c_ms=elapsed,d_extra_ms=round(1000*(monotonic()-started),2))


def score_arm(query, generation, scopes, sources, filters, branches, offers, limit, check):
    """Use STL's existing auxiliary seats. Never feed notes, cards or Wiki text to the model."""
    check()
    require(len(offers)==len(set(offers))<=8 and set(offers)<=sources.keys())
    start = monotonic()
    refs = [dict(id=k,source_revision=sources[k][0].source_revision) for k in offers]
    valid = {row["id"]:row for row in attach_locators(projection.validate_discovery_results(
        "passages",refs,["public"],filters=filters))} if refs else {}
    require(valid.keys()==set(offers))
    setup = round(1000*(monotonic()-start),2)
    def propose(original, auxiliary, *, limit):
        require(not auxiliary and limit==32)
        return seats(original,[valid[k] for k in offers],limit=limit)

    with patch.object(search,"seats",propose):
        result = stack.run_arm(query,generation,scopes,sources,filters,branches,check,request_limit=limit)
    require(result["status"]=="ok" and not result["warnings"] and not result["clipped"])
    result["offer_ms"] = setup
    return result

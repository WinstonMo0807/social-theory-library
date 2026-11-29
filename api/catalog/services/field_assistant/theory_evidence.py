"""Editorial reading notes. A school name can locate a passage, never establish affiliation."""
from django.db.models import F

from catalog import models as m
from catalog.services.knowledge_sources import digest


def theory_evidence(edition, form, query=""):
    revision = m.DocumentRevision.objects.filter(
        asset__edition=edition, asset__kind="normalized", asset__status="ready", asset__is_current=True,
        is_active=True, source_checksum=F("asset__sha256")).order_by("-revision").first()
    if not revision:
        return []
    summary = " ".join(str(form.get(k) or "")[:5000] for k in ("title", "abstract"))
    names = [query.strip()] if isinstance(query, str) and query.strip() else []
    # Name matching happens locally. Only names of existing theory traditions qualify.
    for k in ("theories", "topics"):
        if isinstance(form.get(k), list):
            names += [v.strip() for v in form[k][:15] if isinstance(v, str)]
    nodes = m.KnowledgeNode.objects.filter(node_type="theory_tradition", status="published").order_by("pk")
    readings = m.AssertionSource.objects.filter(document_revision=revision, edition=edition,
        assertion__status__in=["draft","confirmed","published"], assertion__participants__entity__node__in=nodes,
    ).select_related("assertion", "attribution").distinct().order_by("assertion_id", "pk")
    results = []
    seen = set()
    for source in readings[:16]:
        proof = m.EvidenceSegment.objects.filter(anchor__assertion_links__assertion=source.assertion,
            anchor__document_revision=revision, page__document_revision=revision).select_related("page").order_by("order").first()
        if not proof:
            continue
        text = proof.page.text[proof.start:proof.end]
        if not text or digest(text) != proof.content_hash or digest(proof.page.text) != proof.page.content_hash:
            continue
        for node in nodes.filter(entity__assertion_participations__assertion=source.assertion).distinct()[:4]:
            if (node.pk, proof.pk) in seen:
                continue
            seen.add((node.pk, proof.pk))
            results.append({"name": node.canonical_name_zh, "quote": text[:450], "page": proof.page.page_number,
                "url": f"/reader/{revision.asset_id}?page={proof.page.page_number}", "role": source.expression,
                "speaker": source.attribution.label if source.attribution else "", "reviewed": source.assertion.status == "published",
                "basis": "assertion", "revision_id": str(revision.pk)})
            if len(results) == 4:
                return results
    for node in nodes.values("pk", "canonical_name_zh", "canonical_name_en"):
        labels = [v for v in (node["canonical_name_zh"], node["canonical_name_en"]) if v and len(v.strip()) >= 2]
        label = next((v for v in labels if v.casefold() in summary.casefold() or any(v.casefold() == n.casefold() for n in names)), None)
        if not label or any(r["name"] == node["canonical_name_zh"] for r in results):
            continue
        page = revision.page_snapshots.filter(text__contains=label).order_by("page_number").first()
        if page is None or digest(page.text) != page.content_hash:
            continue
        start = page.text.find(label)
        if start < 0:
            continue
        results.append({"name": node["canonical_name_zh"], "quote": page.text[max(0,start-90):start+len(label)+100],
            "page": page.page_number, "url": f"/reader/{revision.asset_id}?page={page.page_number}",
            "basis": "mention", "reviewed": False, "role": "", "speaker": "", "revision_id": str(revision.pk)})
        if len(results) == 4:
            break
    return results

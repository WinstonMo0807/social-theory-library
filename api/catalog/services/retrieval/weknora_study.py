"""Read-only study tools. Never treat a candidate, page link or private note as an assertion."""
from uuid import UUID
from django.core.exceptions import PermissionDenied
from catalog.models import Assertion
from catalog.services.knowledge_public import assertion_data, assertion_public
from catalog.services.semantic_search import viewer_access_statuses
from .locators import current_source_locators
from .weknora import revalidate_public, require, bind

QUESTIONS = {
    "scholar":"思想分期依据哪一版的哪段文字？",
    "work":"哪些差异属于版本、译本或编者注？",
    "tradition":"有明确回应和承继材料，还是平行讨论？",
    "concept":"同一个词在各处的用法和适用范围是否相同？",
    "claim":"谁在说话，作者是否同意？哪些段落限制或反驳它？",
    "method":"作者明说了哪些分析操作？哪些是后来的重构？",
    "experience":"行动主体、次数、持续关系和交接条件分别是什么？",
    "debate":"争议双方各自回应了哪个问题？",
    "history":"区分写作、发表和传播时间。影响关系另需直接材料。",
}


def study_packet(actor, anchors, editions):
    """Resolve an exact selection anew for the current reader; never consume client-supplied text."""
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied
    require(0<len(anchors)<=24 and 0<len(editions)<=24)
    ids=list(dict.fromkeys(str(UUID(str(a))) for a in anchors))
    scope={str(UUID(str(e))) for e in editions}
    access=viewer_access_statuses(authenticated=True)
    locations=current_source_locators([{"anchor_id":i} for i in ids], access)
    require(set(locations)==set(ids) and {v["edition_id"] for v in locations.values()}==scope)
    relations = scoped_assertions(locations, actor)
    return {"sources":[locations[i] for i in ids],"assertions":relations,
            "attribution":"requires_review","comparison":"reader_selection","implies_agreement":False}


def scoped_assertions(locations, actor, *, selected=None):
    """Restrict an already authorized selection to statements with all evidence in scope."""
    scope = {v["edition_id"] for v in locations.values()}
    statements = Assertion.objects.filter(status="published", evidence__anchor_id__in=list(locations))
    if selected is not None:
        statements = statements.filter(pk__in=selected)
    statements = statements.distinct().order_by("pk")[:32]
    current={loc["document_revision_id"] for loc in locations.values()}
    provenance = {(loc["document_revision_id"], loc["edition_id"]): loc["work_id"]
                  for loc in locations.values()}
    relations=[]
    for statement in statements:
        if not assertion_public(statement):
            continue
        links=set(str(i) for i in statement.evidence.values_list("anchor_id",flat=True))
        evidence_sources = list(statement.sources.values_list(
            "document_revision_id", "edition_id", "work_id"))
        if any((str(rev), str(ed)) not in provenance
               or (work and str(work) != provenance[(str(rev), str(ed))])
               for rev, ed, work in evidence_sources):
            continue
        revisions = {str(rev) for rev, _, _ in evidence_sources}
        if not links or not links.issubset(locations) or not revisions or not revisions.issubset(current):
            continue
        if not {locations[a]["document_revision_id"] for a in links}.issubset(revisions):
            continue
        if any(str(i) not in scope for i in statement.participants.exclude(
                edition_id=None).values_list("edition_id",flat=True)):
            continue
        if any(str(i) not in {v["work_id"] for v in locations.values()} for i in
               statement.participants.exclude(work_id=None).values_list("work_id",flat=True)):
            continue
        relations.append(assertion_data(statement,actor))
    return relations


def wiki_draft(topic, sources, manifest, generation):
    """Prepare a review exercise from current public locators only. No automatic publication.

    The Wiki can live in a separate KB. Keep cross-KB chunk IDs in the private
    import manifest, never in the receiving KB's native reference list.
    """
    require(topic in QUESTIONS and 1<=len(sources)<=12)
    revalidate_public(sources, generation)
    bindings=bind(sources,manifest,generation)
    lines=["机器整理的核页清单，尚未审核。", "", QUESTIONS[topic],""]
    dependencies=[]
    for row in bindings.values():
        source=row["source"]
        require(source["access"]=="public")
        anchor=str(UUID(source["anchor"]))
        revision=str(UUID(source["revision"]))
        asset=str(UUID(source["asset"]))
        pages=[s["page_number"] for s in source["segments"]]
        require(pages and all(type(p) is int and p>0 for p in pages))
        link=f"https://books.winstonmo.com/reader/{asset}?page={pages[0]}&anchor={anchor}&revision={revision}"
        lines.append(f"- [材料 {len(dependencies)+1} · PDF 第 {', '.join(map(str,pages))} 页]({link})")
        dependencies.append({"anchor":anchor,"revision":revision,"content_hash":source["anchor_hash"]})
    return {"title":"待核材料 · "+QUESTIONS[topic],"page_type":"comparison" if len(sources)>1 else "synthesis",
            "status":"draft","content":"\n".join(lines),
            "page_metadata":{"origin":"stl_machine_review","topic":topic,"evidence":dependencies}}


def history_outline(actor, anchors, editions):
    """Reading order and explicit assertions, never a chronology inferred from co-occurrence."""
    from catalog.services.discovery_sources import source_queryset

    packet = study_packet(actor, anchors, editions)
    access = viewer_access_statuses(authenticated=True)
    dates = {}
    for edition in source_queryset("edition", access).filter(pk__in=editions).select_related(
            "active_catalog_revision"):
        current = edition.active_catalog_revision
        record = (current.snapshot or {}).get("edition", {})
        dates[str(edition.pk)] = (str(current.document_revision_id), record.get("publication_year"))
    entries = []
    for source in packet["sources"]:
        key = source["edition_id"]
        require(key in dates and dates[key][0] == source["document_revision_id"])
        entries.append({"anchor_id": source["anchor_id"], "work_id":source["work_id"],
                        "edition_id":key, "revision":dates[key][0], "edition_year":dates[key][1],
                        "reader_url":source["reader_url"]})
    questions = []
    for item in packet["assertions"]:
        if item["predicate"] in ("inherits", "influence", "influences", "develops"):
            questions.append({"assertion_id":item["id"], "review":"check_transmission_evidence",
                              "has_support":any(e["stance"] == "supports" for e in item["evidence"])})
    return {"order":"reader_selection", "entries":entries, "assertions":packet["assertions"],
            "review":questions, "implies_agreement":False, "inferred_edges":[]}

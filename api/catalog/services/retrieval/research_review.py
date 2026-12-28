"""Read-only projection for the Mac research desk. No publishing or new data model."""
from uuid import UUID

from catalog.services.knowledge_sources import digest
from .locators import current_source_locators


def citation(loc):
    return (f'https://books.winstonmo.com/reader/{UUID(loc["asset_id"])}'
            f'?page={int(loc["segments"][0]["page_number"])}'
            f'&anchor={UUID(loc["anchor_id"])}&revision={UUID(loc["document_revision_id"])}')


def live_proofs(entries, authorized, statuses):
    """Rebind the entire range. A replacement edition never satisfies an old citation."""
    eligible = {k:e for k,e in entries.items()
                if authorized.get(e["ref"]["edition"]) == e["source_revision"]}
    if not eligible:
        return {}
    rows = [{"anchor_id":e["ref"]["anchor"]} for e in eligible.values()]
    locs = current_source_locators(rows, statuses)
    pages = {}
    if any(e.get("page_digest") for e in eligible.values()):
        from catalog.models import RevisionPage
        # Only read a page after its current authorized anchor has been found.
        wanted={(loc["document_revision_id"],s["page_number"])
                for e in eligible.values() if e.get("page_digest")
                for loc in [locs.get(e["ref"]["anchor"])] if loc
                for s in loc["segments"] if s["page_number"]==e["page"]}
        for rev in {r for r,n in wanted}:
            rows=RevisionPage.objects.filter(document_revision_id=rev,
                    page_number__in=[n for r,n in wanted if r==rev]).values_list("page_number","text")
            pages.update({(rev,n):text for n,text in rows})
    result = {}
    for key, e in eligible.items():
        ref = e["ref"]
        loc = locs.get(ref["anchor"])
        if not loc or (loc["content_hash"],loc["asset_id"],loc["edition_id"],loc["document_revision_id"]) != (
                ref["checksum"],ref["asset"],ref["edition"],ref["revision"]):
            continue
        if ref["segments"] != [{k:s[k] for k in ("page_number","start","end","content_hash")}
                               for s in loc["segments"]]:
            continue
        for s in loc["segments"]:
            if s["page_number"] != e["page"]:
                continue
            if e.get("page_digest"):
                page=pages.get((ref["revision"],e["page"]))
                if not (page and digest(page)==e["page_digest"] and 0<=e["offset"]<e["end"]<=len(page)
                        and max(s["start"],e["offset"])<min(s["end"],e["end"])
                        and page[s["start"]:s["end"]]==s["exact"]):
                    continue
                exact=page[e["offset"]:e["end"]]
            else:
                if not s["start"] <= e["offset"] < e["end"] <= s["end"]:
                    continue
                exact = s["exact"][e["offset"]-s["start"]:e["end"]-s["start"]]
            if digest(exact) == e["check"]:
                result[key] = {"key":key, "url":citation(loc), "exact":exact,
                               "page":e["page"], "edition":loc["edition_id"],
                               "role":e["role"], "voice":e["voice"]}
            break
    return result


def project(blocks, proofs, withdrawn=()):
    """Resolve a dependency DAG fail-closed, including cycles and withdrawn parents."""
    from functools import lru_cache
    blocked = set(withdrawn)
    by_id = {b["id"]:b for b in blocks}
    if len(by_id) != len(blocks) or len(blocks) > 128:
        raise ValueError("invalid block set")
    visiting = set()

    @lru_cache(None)
    def available(key):
        b = by_id.get(key)
        if key in visiting or key in blocked or not b or b.get("state") != "machine_draft":
            return False
        visiting.add(key)
        ok = (bool(b["refs"]) and all(k in proofs for k in b["refs"])
              and all(available(parent) for parent in b.get("depends", [])))
        visiting.remove(key)
        return ok

    return [{"id":b["id"], "title":b["title"], "text":b["text"],
             "proofs":[proofs[k] for k in b["refs"]], "kind":b["kind"]}
            for b in blocks if available(b["id"])]


def question_leads(question, blocks, available, limit=8):
    """Evaluation-only leads. Never serve drafts as assertions, never synthesize quotes."""
    from .wiki_match import probes
    from .section_recall import terms
    tokens = set(probes(question))
    hits = []
    for b in blocks:
        if b["id"] not in available:
            continue
        words = terms(" ".join([b["title"], b["text"], *b.get("questions", [])]))
        matched = sorted(tokens.intersection(words))
        if len(matched) >= 2:
            hits.append((len(matched), b, matched))
    hits.sort(key=lambda x: -x[0])
    leads = {}
    for _, b, matched in hits:
        for key in b["refs"]:
            leads.setdefault(key, []).append({"block":b["id"], "terms":matched})
    return dict(list(leads.items())[:max(0,min(8,limit))])

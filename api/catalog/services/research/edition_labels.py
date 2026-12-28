"""Published edition identity and optional staff page hints, never citation replacements."""
from catalog.models import Page
from catalog.services.academic_reading import ensure
from catalog.services.contribution_scope import whole_edition_contribution
from catalog.services.discovery_sources import edition_revision, source_queryset
from common.capabilities import Capability, has_capability


ROLES = {"author": "著", "translator": "译", "chief_editor": "主编", "editor": "编", "annotator": "注"}
SUGGESTIONS = {"ocr", "sequence"}
SOURCES = {k: str(v) for k, v in Page.LabelSource.choices if k not in {"unknown", "file_index"}}


def describe(item, work, edition, doc, contributors, sha, checksum):
    ensure(work.get("id") == item["work"] and edition.get("id") == item["edition"]
           and doc.get("asset_id") == item["asset"] and doc.get("document_revision_id") == item["rev"]
           and sha and doc.get("asset_sha256") == sha and checksum and doc.get("text_checksum") == checksum,
           "wrong_publication")
    title = (work.get("title") or "").strip()
    ensure(title, "missing_published_title")
    parts = list(dict.fromkeys(str(edition[k]).strip() for k in
                              ("version_label", "publisher", "publication_year") if edition.get(k)))
    people = []
    for row in contributors:
        role = ROLES.get(row.get("role"))
        name = (row.get("name") or "").strip()
        if role and name and whole_edition_contribution(row):
            people.append(f"{name}（{role}）")
    imprint = " · ".join(filter(None, parts)) or "版本信息待核"
    return dict(title=title, imprint=imprint, credits="、".join(dict.fromkeys(people)),
                caption=f"{title} · {imprint} · {item['edition'][:8]}")


def publications(allowed, statuses):
    """Only active reader files. Do not consult working titles, private notes or chapter drafts."""
    rev = "active_catalog_revision__"
    snap = rev + "snapshot__"
    rows = source_queryset("edition", statuses).filter(pk__in=allowed.keys()).values_list(
        "pk", "work_id", "active_catalog_revision_id", rev+"reader_asset_id", rev+"document_revision_id",
        rev+"reader_asset__access_status", rev+"reader_asset__sha256", rev+"document_revision__text_checksum",
        snap+"work", snap+"edition", snap+"document", snap+"contributions")
    out = {}
    for pk, work, pub, asset, revision, access, sha, checksum, w, e, d, people in rows.iterator(chunk_size=20):
        key = str(pk)
        item = allowed[key]
        stamp = edition_revision(pub, revision, checksum, access)
        ensure(key not in out and key == item["edition"] and str(work) == item["work"]
               and str(asset) == item["asset"] and str(revision) == item["rev"]
               and access in statuses and access == item["access"] and stamp == item["revision"]
               and item["scope"] == f"edition:{pk}:{stamp}", "stale_edition")
        out[key] = describe(item, w or {}, e or {}, d or {}, people or [], sha, checksum)
    ensure(out.keys() == allowed.keys(), "edition_unavailable")
    return out


def page_map(user, item, check):
    """Only the current asset's working labels. Staff access is additional to desk and edition access."""
    check()
    if not has_capability(user, Capability.ACCESS_BACK_OFFICE):
        return None
    rows = Page.objects.filter(asset_id=item["asset"], asset__edition_id=item["edition"]).order_by(
        "index").values_list("index", "printed_label", "label_source", "is_label_manual")
    result = {}
    for n, label, source, manual in rows.iterator(chunk_size=256):
        if n % 128 == 1:
            check()
        ensure(n not in result and n > 0, "duplicate_page")
        result[n] = (label or "", source, manual)
    return result


def annotations(page, mapping):
    """A current source matching a fixed label is not provenance for the historical revision."""
    fixed = (page.label or "").strip()
    current, source, manual = (mapping or {}).get(page.number, ("", "", False))
    current = current.strip()
    if current and current == fixed and source in SOURCES:
        return dict(currentSource=SOURCES[source], suggested="")
    if current and not fixed and source in SUGGESTIONS and not manual:
        return dict(currentSource=SOURCES[source], suggested=current)
    return dict(currentSource="", suggested="")

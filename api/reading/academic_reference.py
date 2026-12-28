"""Bridge a verified scholarly interval to the existing private-research resolver, without writes."""
from rest_framework.exceptions import PermissionDenied

from catalog.services.academic_reading import ensure
from catalog.services.retrieval.academic_exact import live_scope
from . import research


def research_reference(user,book,proof):
    """Read through the normal selection ACL. Return only identifiers, never persist a quote."""
    if not user or not user.is_authenticated or not user.is_active:
        raise PermissionDenied()
    edition=book.source["edition"]
    scope=live_scope(user,[edition])
    item,=scope[2]
    ensure(all(item[k]==proof[k] for k in ("work","edition","asset","rev","revision")),"revised_source")
    exact=book.verify(proof)
    ensure(1<=len(exact)<=20,"selection_count")
    anchors=[dict(asset_id=item["asset"],edition_id=edition,work_id=item["work"],
                  document_revision_id=item["rev"],pdf_page=s["page_number"],
                  content_hash=book.pages[s["page_number"]-1].checksum,
                  selection_start=s["start"],selection_end=s["end"]) for s in proof["segments"]]
    raw=anchors[0] if len(anchors)==1 else dict(anchors=anchors)
    fresh=research.resolve_reference(raw,research.citation_reader(user),strict=True)
    parts=fresh.get("anchors",[fresh])
    ensure(len(parts)==len(exact) and fresh["source_status"]=="available"
           and fresh["quote"]=="\n".join(exact),"selection_changed")
    for wanted,part,text in zip(anchors,parts,exact,strict=True):
        ensure(part["quote"]==text and all(part[k]==v for k,v in wanted.items()),"address_changed")
    ensure(live_scope(user,[edition])==scope,"access_changed")
    return dict(reference=research.compact_reference(fresh),proof=proof["id"],
                reader_url=parts[0]["reader_url"],source_status="available")

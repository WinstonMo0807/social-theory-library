"""Resolve an explicitly requested account against the actual cited sources."""
import re

from django.db.models import F

from catalog.models import CatalogPublicationRevision, RevisionPage
from catalog.services.contribution_scope import whole_edition_contribution
from catalog.services.knowledge_sources import digest


_NAME = r"[A-Z][A-Za-zÀ-ž.’'-]*(?:[ ]+[A-Z][A-Za-zÀ-ž.’'-]*){0,3}"
_ACCOUNT = re.compile(r"\b(?:[Ff]rom|[Ii]n)\s+(" + _NAME + r")[’']s\s+(?:account|argument|analysis|discussion)\b")
_CHINESE_ACCOUNT = re.compile(r"(?:按照|依据|根据)([\u3400-\u9fff·]{2,16})(?:先生|女士|教授)的(?:论述|论证|分析)")
_FOREWORD_NAME = re.compile(r"(?<![A-Za-z])(" + _NAME + r")\s*(?:(?:所作|所写|撰写|在|的)\s*){0,2}序(?:言|文)")
_CREDIT = re.compile(r"(?P<printed>[\u3400-\u9fff]{1,12}(?:[·・][\u3400-\u9fff]{1,12})+)"
    r"\s*[（(]\s*(?P<latin>[A-Za-zÀ-ž. ’'-]{2,90})\s*[)）]\s*(?:先生|女士|教授|博士)?"
    r"\s*(?:为|為|给|給)(?:本书|本書|此书|此書)(?:作序|写序|撰序|作序言)")


def _mentions(name, text):
    if re.search(r"[A-Za-z]", name):
        return re.search(r"(?<![A-Za-z])"+re.escape(name)+r"(?![A-Za-z])", text, re.I) is not None
    return name in text


def _credited_signature(name, signature, text):
    surname = re.sub(r"^(?:[A-Za-z]\.\s*)+", "", signature).split("·")[-1]
    result = []
    for credit in _CREDIT.finditer(text):
        # Some retained OCR joins the tokens in a printed Latin name.
        latin = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", credit["latin"])
        printed_surname = re.split(r"[·・]", credit["printed"])[-1]
        if printed_surname == surname and _mentions(name, latin):
            result.append(credit.span())
    return result


def named_foreword_author(question):
    match = _FOREWORD_NAME.search(question)
    return match.group(1) if match else ""


def named_foreword_sections(question, sections, cache, dated_signature):
    """Bind a named bilingual foreword to both a closing byline and a source credit."""
    name = named_foreword_author(question)
    if not name:
        return None
    confirmed = {}
    for revision, first, last in sections:
        key = revision, first, last, name
        if key not in cache:
            pages = list(RevisionPage.objects.filter(document_revision_id=revision,
                page_number__range=(last,last+6)).order_by("page_number").values("page_number","text","content_hash"))
            proofs = []
            if pages and pages[0]["page_number"] == last and digest(pages[0]["text"]) == pages[0]["content_hash"]:
                signature = dated_signature(pages[0]["text"])
                if signature:
                    for page in pages:
                        if digest(page["text"]) != page["content_hash"]:
                            continue
                        for start, end in _credited_signature(name, signature, page["text"]):
                            proofs.append({"signature":signature,"signed_page":last,"signature_page_sha256":pages[0]["content_hash"],
                                "credit_page":page["page_number"],"start":start,"end":end,"page_sha256":page["content_hash"]})
            cache[key] = proofs[0] if len(proofs) == 1 else None
        if cache[key]:
            confirmed[(revision,first,last)] = cache[key]
    return confirmed


def requested_author_sources(question, evidence):
    """Return None for unrestricted questions, otherwise IDs with an observable link.

    A mention or byline only permits further checking. It cannot establish that
    a speaker endorsed a proposition. Forewords cannot inherit the book byline.
    """
    match = _ACCOUNT.search(question) or _CHINESE_ACCOUNT.search(question)
    if not match or not any(row.get("source_work") for row in evidence):
        return None
    name = match.group(1)
    eligible = {row["id"] for row in evidence if _mentions(name, row["exact"])}
    by_revision = {}
    for row in evidence:
        revision = row.get("locator", {}).get("document_revision_id")
        if row["id"] not in eligible and revision:
            by_revision.setdefault(str(revision), []).append(row)
    published = CatalogPublicationRevision.objects.filter(status="active",
        edition__active_catalog_revision_id=F("pk"), document_revision_id__in=by_revision)
    for revision, snapshot in published.values_list("document_revision_id", "snapshot"):
        people = [entry.get("person") or {} for entry in snapshot.get("contributions", [])
                  if entry.get("role") == "author" and whole_edition_contribution(entry)]
        for person in people:
            labels = [person.get(key) or "" for key in ("original_name", "preferred_name", "citation_name")]
            if person.get("authority_status") != "verified" or not any(_mentions(name, value) for value in labels):
                continue
            for row in by_revision[str(revision)]:
                # Named supporting authors in other people's introductory
                # material need a textual mention or their actual signature.
                if row.get("section_role") in {"foreword","preface","translator","afterword"}:
                    if not any(label and label in row["exact"] for label in labels):
                        continue
                eligible.add(row["id"])
    return eligible


def titled_section_sources(question, sources, cache):
    """Bind a named book section to an exact title or an attested locative title variant."""
    match = re.search(r"《([^《》]{1,150})》(?:一书)?(?:的)?(?:序言|序文|前言|导言|附录|后记)", question)
    if not match:
        return sources
    requested = match[1]
    compact = "".join(requested.split())
    exact = [row for row in sources if "".join(row.get("source_work", "").split()) == compact]
    if exact:
        return exact
    result = []
    for row in sources:
        title = "".join(row.get("source_work", "").split())
        if not title or title.replace("上的", "的") != compact.replace("上的", "的"):
            continue
        revision = row["locator"]["document_revision_id"]
        start = row["source_section"]["first_page"]
        key = revision, start, requested
        if key not in cache:
            literal = "《" + requested + "》"
            witness = RevisionPage.objects.filter(document_revision_id=revision, page_number__lte=start,
                text__contains=literal).order_by("page_number").values("page_number","text","content_hash").first()
            cache[key] = None
            if witness and digest(witness["text"]) == witness["content_hash"]:
                offset = witness["text"].index(literal)
                cache[key] = {"exact": literal, "page": witness["page_number"], "start": offset,
                              "end": offset+len(literal), "page_sha256": witness["content_hash"]}
        if cache[key]:
            result.append({**row, "source_section":{**row["source_section"], "title_attestation":cache[key]}})
    return result

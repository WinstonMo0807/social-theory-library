"""Recover original passages in explicitly requested front or back matter."""
import math
import re
from collections import Counter
from itertools import groupby
from unicodedata import normalize

from django.db.models.functions import Substr

from catalog.models import RevisionPage
from catalog.discovery_index_models import DiscoveryDocument

# More specific roles precede generic headings. An author's signature is never
# inferred from a role or from the author name on the catalogue record.
ROLES = {
    "translator": ("译者序", "译序", "代译序", "译后记", "translator's preface"),
    "foreword": ("序言", "序文", "序", "foreword"),
    "preface": ("前言", "preface"),
    "intro": ("导言", "引言", "导论", "绪论", "introduction"),
    "afterword": ("后记", "跋", "afterword", "epilogue"),
    "appendix": ("附录", "appendix"),
}
HEADINGS = {word:role for role, words in ROLES.items() for word in words}
ENDS = {"致谢","目录","参考文献","索引","正文","acknowledgments","contents","index","bibliography"}
NUMBERED = re.compile(r"^(?:第[零〇一二三四五六七八九十百千两\d]+[章讲篇]|chapter\s+(?:\d+|[ivxlcdm]+)\b)", re.I)
TOKEN = re.compile(r"[a-z]{2,}|[\u3400-\u9fff]+", re.I)


def requested_roles(query):
    query = normalize("NFKC", query).casefold()
    return {role for role, words in ROLES.items() if any(word in query for word in words if len(word) > 1)}


def opening_marker(prefix):
    lines = list(re.finditer(r"[^\s][^\n\r]*", prefix))[:4]
    if lines and lines[0].group().strip().isdigit():
        lines = lines[1:]
    if not lines:
        return None
    first = lines[0]
    candidates = [first]
    if len(first.group().strip()) == 1 and len(lines) > 1:
        candidates.insert(0, lines[1])
    for last in candidates:
        end = last.start() + len(last.group().rstrip())
        exact = prefix[first.start():end]
        value = "".join(normalize("NFKC", part).strip().casefold() for part in exact.splitlines())
        role = HEADINGS.get(value)
        if role or value in ENDS or NUMBERED.match(value):
            return role or "boundary", exact, first.start(), end
    return None


def opening(prefix):
    marker = opening_marker(prefix)
    return marker[0] if marker else None


def section_ranges(pages, roles):
    opened = None
    for page, prefix in pages:
        role = opening(prefix)
        if role is None or (opened and role == opened[1]):
            continue
        if opened and page-opened[0] <= 32:
            yield opened[0], page-1, opened[1]
        opened = (page,role) if role in roles else None


def terms(text):
    result = Counter()
    for token in TOKEN.findall(normalize("NFKC", text).casefold()):
        if token.isascii():
            result[token] += 1
        else:
            result.update(token[k:k+2] for k in range(len(token)-1))
    return result


def section_observations(revisions, roles):
    if not revisions or not roles:
        return {}
    prefixes = (RevisionPage.objects.filter(document_revision_id__in=revisions)
        .annotate(prefix=Substr("text", 1, 192)).order_by("document_revision_id", "page_number")
        .values_list("document_revision_id", "page_number", "prefix", "content_hash"))
    facts = {}
    for revision, group in groupby(prefixes, key=lambda row: row[0]):
        pages = {number: (prefix, checksum) for _, number, prefix, checksum in group}
        sections = {}
        for start, end, role in section_ranges(((n, pair[0]) for n, pair in pages.items()), roles):
            prefix, checksum = pages[start]
            _, exact, left, right = opening_marker(prefix)
            fact = {"role": role, "page": start, "last_page": end, "exact": exact, "start": left,
                    "end": right, "page_sha256": checksum, "document_revision_id": str(revision)}
            sections.update(dict.fromkeys(range(start, end + 1), fact))
        facts[str(revision)] = sections
    return facts


def attach_observed_sections(rows, observations):
    for row in rows:
        fact = observations.get(str(row.get("document_revision_id")), {}).get(row.get("pdf_page"))
        if fact:
            path = row.get("chapter_path") or []
            row["observed_section"] = fact
            if fact["exact"] not in path:
                row["source_outline_path"] = path
                row["section_title"] = fact["exact"]
                row["chapter_path"] = [fact["exact"]]
    return rows


def scoped_passages(query, seeds, generation, access, filters, *, observations=None, context_pairs=None):
    roles = requested_roles(query)
    if (not roles or generation is None or filters.get("search_scope") or filters.get("authors")
            or filters.get("languages") or filters.get("_keyword_only") or filters.get("_baseline")):
        return []
    revisions = list(dict.fromkeys(str(s["document_revision_id"]) for s in seeds if s.get("document_revision_id")))[:12]
    scopes = {row["scope_token"] for row in seeds if row.get("scope_token")}
    if not revisions or not scopes:
        return []
    facts = section_observations(revisions, roles)
    by_revision = {rid: {page: (rid, fact["page"], fact["last_page"], fact["role"])
                         for page, fact in pages.items()} for rid, pages in facts.items()}
    if observations is not None:
        observations.update(facts)
    query_terms = terms(query)
    for words in ROLES.values():
        for word in words:
            for term in terms(word):
                query_terms.pop(term, None)
    if not query_terms:
        return []
    candidates = []
    frequency, endpoints = Counter(), {}
    for revision in revisions:
        if not by_revision.get(revision):
            continue
        documents = DiscoveryDocument.objects.filter(generation=generation, channel="passages",
            access_status__in=access, keyword_ready=True, document_revision_id=revision,
            scope_token__in=scopes, payload__pdf_page__in=list(by_revision[revision])
            ).order_by("payload__pdf_page","payload__source_start_offset","start_offset","pk")
        for document_id, text, page in documents.values_list("pk","text","payload__pdf_page")[:192]:
            parent = by_revision[revision][page]
            bounds = endpoints.setdefault(parent, {})
            if page == parent[1]:
                bounds.setdefault("opening", str(document_id))
            if page == parent[2]:
                bounds["closing"] = str(document_id)
            overlap = terms(text).keys() & query_terms.keys()
            if overlap:
                candidates.append((str(document_id),overlap,parent))
                frequency.update(overlap)
    scores = {k:math.log1p((len(candidates)+1)/(v+1)) for k,v in frequency.items()}
    candidates.sort(key=lambda c:-sum(scores[k] for k in sorted(c[1])))
    # The calling retrieval pipeline rechecks the current source, exact passage,
    # facet permissions and revision before admitting an identity or ranking it.
    if not candidates:
        return []
    ranked = [item[0] for item in candidates]
    # Offer both source boundaries for the best lexical section matches.
    # Final use depends on a matching body passage surviving ordinary ranking.
    parents = list(dict.fromkeys(item[2] for item in candidates))[:3]
    contexts = []
    for parent in parents:
        bounds = endpoints[parent]
        if "opening" not in bounds or "closing" not in bounds:
            continue
        contexts.extend(bounds.values())
        if context_pairs is not None:
            context_pairs[parent] = tuple(bounds.values())
    ranked = list(dict.fromkeys([*ranked[:3], *contexts, *ranked[3:]]))
    return [{"id":key} for key in ranked[:24]]


def retain_section_context(rows, context_pairs):
    """Keep boundaries of one highly ranked signed section within its reading context."""
    if not context_pairs:
        return rows
    by_id = {str(row["id"]): row for row in rows}
    for body in rows[:3]:
        fact = body.get("observed_section") or {}
        if fact.get("role") not in {"foreword", "translator", "preface", "afterword"}:
            continue
        parent = (str(body["document_revision_id"]), fact["page"], fact["last_page"], fact["role"])
        if not fact["page"] < body["pdf_page"] < fact["last_page"]:
            continue
        pair = context_pairs.get(parent, ())
        context = [by_id[key] for key in pair if key in by_id and by_id[key].get("observed_section") == fact]
        if not context:
            continue
        # Preserve stronger hits and avoid repeating rows already in the prefix.
        prefix = rows[:8]
        seen = {str(row["id"]) for row in prefix}
        added = [row for row in context if str(row["id"]) not in seen]
        added_ids = {str(row["id"]) for row in added}
        return [*prefix, *added, *(row for row in rows[8:] if str(row["id"]) not in added_ids)]
    return rows


def section_reference(row):
    fact = row.get("observed_section")
    if not fact:
        return {}
    return {"observed_section": {key:fact[key] for key in ("document_revision_id","page","last_page","role","page_sha256")}}


def rebind_section_references(rows, references):
    """Re-read bounded immutable page prefixes after permission and revision checks."""
    from django.db.models import Q
    refs = {str(r.get("id")): r for r in references if r.get("observed_section")}
    if not refs:
        return rows
    intervals = set()
    for row in rows:
        ref = refs.get(str(row.get("id")), {})
        fact = ref.get("observed_section") or {}
        revision = str(row.get("document_revision_id"))
        first, last = fact.get("page"), fact.get("last_page")
        if (revision == fact.get("document_revision_id") and row.get("source_revision") == ref.get("source_revision")
                and type(first) is int and type(last) is int and 0 <= last-first < 32
                and first <= row["pdf_page"] <= last and fact.get("role") in ROLES):
            intervals.add((revision, first, last, fact["role"], fact.get("page_sha256")))
    if not intervals:
        return rows
    scopes = Q(pk__in=[])
    for rev, first, last, _, _ in intervals:
        scopes |= Q(document_revision_id=rev, page_number__range=(first,last+1))
    prefix_rows = (RevisionPage.objects.filter(scopes).annotate(prefix=Substr("text",1,192))
                   .values_list("document_revision_id","page_number","prefix","content_hash"))
    pages = {(str(rev),n): (text,checksum) for rev,n,text,checksum in prefix_rows}
    facts = {}
    for rev, first, last, role, checksum in intervals:
        prefix, observed_hash = pages.get((rev, first), ("",None))
        if observed_hash != checksum or not all((rev,n) in pages for n in range(first,last+2)):
            continue
        ranges = section_ranges(((n,pages[rev,n][0]) for n in range(first,last+2)), {role})
        if (first,last,role) not in ranges:
            continue
        _, exact, left, right = opening_marker(prefix)
        fact = {"role":role, "page":first, "last_page":last, "exact":exact, "start":left, "end":right,
                "document_revision_id":rev,"page_sha256":checksum}
        facts.setdefault(rev, {}).update(dict.fromkeys(range(first,last+1), fact))
    return attach_observed_sections(rows,facts)

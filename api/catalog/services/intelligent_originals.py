"""Resolve fresh passage links for the active, readable copy. Never called from a model tool."""
import re

from common.capabilities import Capability, has_capability
from catalog.relation_source_anchor import public_anchor_rows, valid_locator
from .intelligent_citations import published_copies
from .shared_curation import source_payload


# Map only short, established search terms. These are query expansions, not classifications.
CONCEPTS = {
    "state autonomy": "国家自主性", "comparative historical": "比较历史",
    "state capacity": "国家能力", "historical sociology": "历史社会学",
    "path dependence": "路径依赖", "political economy": "政治经济学",
    "collective action": "集体行动", "social structure": "社会结构",
    "political opportunity": "政治机会", "class conflict": "阶级冲突",
    "social movement": "社会运动", "social revolution": "社会革命",
}


def search_terms(title, plan, scope=None):
    current=(scope or {}).get("terms",{})
    query=" ".join(current.get("terms",[])+current.get("contrast",[]))
    recent=[]
    for phrase,aliases in (
        (r"controlled comparison|受控比较|控制比较", ["控制比较","比较方法"]),
        (r"comparative histor|historical compar|比较历史", ["比较历史分析","比较研究"]),
        (r"comparative method|比较方法", ["比较方法"]),
    ):
        if re.search(phrase,query,re.I):
            recent.extend(aliases)
    for concept,local in CONCEPTS.items():
        if re.search(r"\b"+concept+r"s?\b",query,re.I):
            recent.append(local)
    terms = [s for s in plan.get("local", []) if s!=title]
    for query in plan.get("research", []):
        for term, local in CONCEPTS.items():
            if (re.search(r"\b"+term+r"s?\b",query,re.I) and local!=title
                    and not any(local in t for t in terms)):
                terms.append(local)
    return list(dict.fromkeys(recent[:3]+terms))[:5]


def readable(title,actor):
    if not (getattr(actor,"is_active",False) and all(has_capability(actor,k) for k in
            (Capability.EDIT_METADATA, Capability.RUN_ENRICHMENT))):
        return []
    editions = published_copies(title)
    if len(editions)!=1:
        return []
    edition = editions[0]
    revision = edition.active_catalog_revision.document_revision_id
    if not revision:
        return []
    rows = public_anchor_rows(authenticated=True).filter(document_revision_id=revision, page__asset__edition_id=edition.pk)
    return revision,rows


def locate(span,title,revision):
    if (not valid_locator(span,revision) or
            (span.page.text or "")[span.start_offset:span.end_offset]!=span.original_text):
        return
    source=source_payload("span",span,public=True,authenticated=True)
    if not source["public_eligible"] or not source["reader_url"] or source["work_title"]!=title:
        return
    return dict(page=span.page_number,edition=source["edition_label"],printed=source["printed_label"],
                url=source["reader_url"]+f"&passage={span.pk}&revision={revision}")


def chapter_links(title,actor):
    # Re-resolve the current, readable edition. A translated edition has its own pagination.
    found=readable(title,actor)
    if not found:
        return []
    revision,rows=found
    results={}
    headings=rows.filter(start_offset=0,original_text__regex=r"^第[一二三四五六七八九十]+章[[:space:]]")
    for span in headings.order_by("page_number","pk")[:100]:
        match=re.match(r"^(第[一二三四五六七八九十]+章)[ \t]*\r?\n+\s*([^\n]{2,45})\s*\n",span.original_text)
        if not match or match[1] in results or re.search(r"[…。！？]|\.{3}|[0-9]$",match[2]):
            continue
        link=locate(span,title,revision)
        if link:
            results[match[1]]=dict(link,title=match[1]+" "+match[2].strip())
    return list(results.values())


def originals(title, terms, actor):
    terms = list(dict.fromkeys(s for s in terms if isinstance(s, str) and s != title
                               and re.fullmatch(r"[\u3400-\u9fff·]{3,22}", s)))[:5]
    found=terms and readable(title,actor)
    if not found:
        return []
    revision,rows=found
    pages, seen = [], set()
    for term in terms:
        matches = rows.filter(original_text__contains=term).order_by("page_number","start_offset","pk")[:80]
        def score(span):
            s = span.original_text
            return (bool(span.printed_page_label or span.page.printed_label), sum(t in s for t in terms),
                    min(3, s.count(term)), min(3, s.count("。")), min(320, len(s)))
        for span in sorted(matches, key=score, reverse=True):
            s = span.original_text
            index = s.find(term)
            if (index<0 or span.page_number in seen or len(s)<68 or "。" not in s
                    or re.search(r"…{2,}|\.{5,}|目录\s*$",s)):
                continue
            link=locate(span,title,revision)
            if not link:
                continue
            start, end = max(0,index-42), min(len(s),index+len(term)+64)
            pages.append(dict(title=title, term=term, **link,
                              excerpt=("…" if start else "")+s[start:end]+("…" if end<len(s) else "")))
            seen.add(span.page_number)
            break
    return pages

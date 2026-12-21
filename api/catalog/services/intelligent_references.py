"""Read-only, short public lookups. Never import a search result as academic evidence."""
import hashlib
import re
import unicodedata
from urllib.parse import quote

import httpx
from django.core.cache import cache
from django.utils.html import strip_tags
from rest_framework.exceptions import ValidationError

from catalog.contracts.identifiers import normalize_isbn, valid_isbn, valid_doi
from .field_assistant.reference_sources import WIKIDATA
from .intelligent_harness import LOCAL_ONLY, WRITE
from .intelligent_sources import public_line
from .research_sources import research_source_enabled

KINDS = ("book", "person", "subject")
DOI = re.compile(r"10\.[0-9]{4,9}/[-._;()/:a-z0-9]+", re.I)
PRIVATE = re.compile(r"未公开|未发表|未发布|未出版|私稿|内部|私人|草稿|保密|私有|笔记|未刊|机密|私信|原文|测试账号|private|draft|confidential", re.I)


def clean_query(kind, raw):
    term = unicodedata.normalize("NFKC", raw).strip()
    if (kind not in KINDS or not public_line(term) or LOCAL_ONLY.search(term)
            or WRITE.search(term) or PRIVATE.search(term)):
        return ""
    if kind == "book":
        if DOI.fullmatch(term) and valid_doi(term):
            return term
        isbn = normalize_isbn(term)
        if isbn and valid_isbn(isbn):
            return isbn
    if (not re.fullmatch(r"[\w·\-'《》() 、]{2,48}", term) or re.search(r"\d{7}|_", term)
            or not re.search(r"[^\W\d_]", term)):
        return ""
    return term if len(_key(term)) >= 2 else ""


def _read(url, **params):
    with httpx.stream("GET", url, params=params,
                      headers={"User-Agent": "STL/1.0 (library metadata; https://books.winstonmo.com)"},
                      timeout=httpx.Timeout(7, connect=3), trust_env=False, follow_redirects=False) as response:
        response.raise_for_status()
        body = bytearray()
        for block in response.iter_bytes():
            body.extend(block)
            if len(body) > 1024 * 1024:
                raise ValueError("metadata too large")
        import json
        return json.loads(body)


def _text(value):
    return " ".join(strip_tags(value).split())[:155] if isinstance(value, str) else ""


def _key(value):
    return re.sub(r"[\s《》]+", "", unicodedata.normalize("NFKC", value)).casefold()


def _person(term, *, profile=False):
    url = WIKIDATA + "w/api.php"
    found = _read(url, action="wbsearchentities", format="json", language="zh", search=term, limit=12)
    ids = [p["id"] for p in found["search"] if re.fullmatch(r"Q[1-9]\d*", str(p.get("id", "")))
           and _key(term) in {_key(p.get("label", "")), _key(p.get("match", {}).get("text", ""))}]
    if not ids:
        return []
    entities = _read(url, action="wbgetentities", format="json", ids="|".join(ids),
                     props="claims|labels|descriptions|sitelinks" if profile else "claims|labels", languages="en|zh",
                     **({"sitefilter":"zhwiki"} if profile else {}))["entities"]
    from datetime import date
    results = []
    for key in ids:
        row = entities.get(key, {})
        def values(prop, field):
            for claim in row.get("claims", {}).get(prop, []):
                if claim.get("rank") != "deprecated":
                    value = claim["mainsnak"].get("datavalue", {}).get("value")
                    if isinstance(value, dict) and (field != "time" or value.get("precision", 0) >= 9):
                        yield value.get(field, "")
        if "Q5" not in values("P31", "id"):
            continue
        english = _text(row.get("labels", {}).get("en", {}).get("value"))
        facts = [english]
        identity = {}
        if (public_line(english) and re.fullmatch(r"[A-Za-zÀ-ž][A-Za-zÀ-ž .’'-]{1,78}", english)
                and _key(english) != _key(term)):
            identity["originalName"] = english
        ambiguous = False
        for prop, suffix in (("P569", "年生"), ("P570", "年卒")):
            years = {s[1:5] for s in values(prop, "time") if re.match(r"^\+\d{4}-", s)}
            if len(years) == 1:
                year = years.pop()
                if 1000 <= int(year) <= date.today().year:
                    facts.append(year+suffix)
                    identity["birthYear" if prop == "P569" else "deathYear"] = year
                else:
                    ambiguous = True
            elif years:
                ambiguous = True
                facts.append("出生年有分歧" if prop == "P569" else "逝世年有分歧")
        facts.append(key)
        result = dict(label=term, text=" · ".join(filter(None, facts)), url=WIKIDATA+"wiki/"+key)
        if profile:
            note=_text(row.get("descriptions",{}).get("zh",{}).get("value"))
            if public_line(note):
                result["role"]=note
            if row.get("sitelinks",{}).get("zhwiki",{}).get("title")==term:
                result["exact_title"]=True
                employers=list(dict.fromkeys(v for v in values("P108","id") if re.fullmatch(r"Q[1-9]\d*",str(v))))
                if employers:
                    result["employers"]=employers[:4]
            ids_baidu={str(v.get("mainsnak",{}).get("datavalue",{}).get("value")) for v in row.get("claims",{}).get("P15014",[])
                       if v.get("rank")!="deprecated"}
            if len(ids_baidu)==1 and re.fullmatch(r"[1-9]\d{1,13}",str(next(iter(ids_baidu)))):
                result["baidu"]="https://baike.baidu.com/item/"+ids_baidu.pop()
        if (len(ids) == 1 and not ambiguous and identity
                and identity.get("birthYear", "") <= identity.get("deathYear", "9999")):
            result["identity"] = identity
            # A name may also retrieve institutions or book titles. On a partial
            # result page the editor requires both existing dates to agree.
            if "search-continue" in found:
                result["partial"] = True
        results.append(result)
    return results


def _works(term, book):
    params = {"rows": 10, "select": "title,author,container-title,published,DOI,type,ISBN,publisher,update-to"}
    isbn = book and term.isalnum() and valid_isbn(term)
    doi = book and DOI.fullmatch(term)
    if isbn or doi:
        params["filter"] = ("isbn:" if isbn else "doi:") + term
    else:
        params["query.title"] = term
        if not book:
            params.update(rows=12, select="title,author,container-title,published,DOI,type,update-to")
    items = _read("https://api.crossref.org/works", **params)["message"]["items"]
    out, seen = [], set()
    for row in items:
        title = _text((row.get("title") or [""])[0])
        venue = _text((row.get("container-title") or [""])[0])
        code = row.get("DOI", "").lower()
        if (not title or not DOI.fullmatch(code) or code in seen or row.get("update-to")
                or re.search(r"撤稿|撤回|更正|retract|withdrawn|erratum|correction:", title, re.I)):
            continue
        if not book and (row.get("type") not in {"journal-article", "book-chapter"} or not venue):
            continue
        if book and not doi and row.get("type") not in {"book", "monograph", "edited-book", "reference-book"}:
            continue
        if isbn:
            if term not in {normalize_isbn(i) for i in row.get("ISBN", [])}:
                continue
        elif doi:
            if code != term.lower():
                continue
        elif (book and _key(term) != _key(title)) or (not book and _key(term) not in _key(title)):
            continue
        authors = []
        for author in row.get("author", [])[:3]:
            family, given = _text(author.get("family")), _text(author.get("given"))
            authors.append((family+given if re.search(r"[\u3400-\u9fff]", family) else
                            " ".join([given, family]).strip()) or _text(author.get("name")))
        parts = row.get("published", {}).get("date-parts") or [[]]
        year = str(parts[0][0]) if parts[0] else ""
        if not book and (not any(authors) or not re.fullmatch(r"\d{4}", year)):
            continue
        facts = ["、".join(filter(None, authors)), venue or _text(row.get("publisher")), year, code]
        out.append(dict(label=title, text=" · ".join(filter(None, facts)), url="https://doi.org/"+quote(code, safe="/")))
        seen.add(code)
    return out[:3]


def _books(term):
    data = _read("https://openlibrary.org/search.json", **{
        "isbn" if valid_isbn(term) else "title": term, "limit": 4,
        "fields": "key,title,author_name,first_publish_year,isbn"})
    results = []
    for doc in data["docs"]:
        title, key = _text(doc.get("title")), doc.get("key", "")
        if not re.fullmatch(r"/works/OL[0-9]+W", key):
            continue
        if valid_isbn(term):
            if term not in {normalize_isbn(i) for i in doc.get("isbn", [])}:
                continue
        elif _key(term) != _key(title):
            continue
        year = doc.get("first_publish_year")
        facts = ["、".join(map(_text, doc.get("author_name", [])[:3])), f"首版 {year} 年" if type(year) is int else ""]
        if title:
            results.append(dict(label=title, text=" · ".join(filter(None, facts)), url="https://openlibrary.org"+key))
    return results[:3]


def lookup(kind, raw, actor):
    term = clean_query(kind, raw)
    if not term:
        raise ValidationError("只填可公开的姓名、题名、书号或学术词。")
    links, notes = [], []
    providers = [("wikidata", "Wikidata", _person)] if kind == "person" else [
        ("crossref", "Crossref", lambda q: _works(q, kind == "book"))]
    if kind == "book" and not DOI.fullmatch(term):
        providers.insert(0, ("openlibrary", "Open Library", _books))
    more = []
    for provider, label, get in providers:
        if not research_source_enabled(provider):
            notes.append(label+" 未启用。")
            continue
        tag = "stli:public:v2:" + hashlib.sha256(f"{kind}/{provider}/{term}".encode()).hexdigest()
        result = cache.get(tag)
        if result is None:
            if not cache.add(tag+":pending", 1, 18):
                notes.append(label+" 正在查询，请稍后再看。")
                continue
            try:
                for scope, limit in (("site", 50), (str(actor.pk), 12)):
                    key = "stli:public:limit:"+scope
                    cache.add(key, 0, 60)
                    if cache.incr(key) > limit:
                        break
                else:
                    try:
                        result = get(term)
                    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError, IndexError):
                        result = False
                    cache.set(tag, result, 21600 if result else 180)
            finally:
                cache.delete(tag+":pending")
        if result is None:
            notes.append("查询较多，请稍后再试。")
        elif result is False:
            notes.append(label+" 暂时无法访问。")
        elif not result:
            notes.append(label+" 没有找到匹配记录。")
        else:
            links.extend(dict(row, kind=label, external=True) for row in result)
    q = quote(term, safe="")
    if kind == "book":
        more.append(dict(label="豆瓣读书", url="https://search.douban.com/book/subject_search?search_text="+q))
    if kind == "person":
        more.append(dict(label="百度百科", url="https://baike.baidu.com/item/"+q))
    more.extend([dict(label="中国知网", url="https://kns.cnki.net/kns8s/defaultresult/index?kw="+q),
                 dict(label="Google 学术", url="https://scholar.google.com/scholar?q="+q)])
    return {"links": links, "notes": notes, "manual_links": more, "term": term}

"""Search fixed reference catalogues directly. Descriptions are research leads."""
from datetime import timedelta
from html.parser import HTMLParser
import re

import httpx
from django.utils import timezone
from catalog.services.field_enrichment.types import SearchResult
from catalog.services.field_enrichment.web import WebSearchError
from catalog.services.knowledge_sources import digest
from ingestion.models import SourceRecord

SEP = "https://plato.stanford.edu/"
WIKIDATA = "https://www.wikidata.org/"
HEADERS = {"User-Agent": "SocialTheoryLibrary/1.0 (catalogue reference lookup)"}


class PageTitle(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_title = False
        self.title = ""

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, value):
        if self.in_title:
            self.title += value


def fetch(url, **params):
    with httpx.stream("GET", url, params=params or None, headers=HEADERS, timeout=4,
                      trust_env=False, follow_redirects=False) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if url.startswith(SEP) and b"</head>" in body:
                break
            if len(body) > 1024 * 1024:
                raise ValueError("response too large")
        return bytes(body)


def search_reference(source, query, limit=6):
    fingerprint = digest(["curation.reference.v2", source, query.casefold(), limit])
    provider = "curation:" + source
    now = timezone.now()
    saved = SourceRecord.objects.filter(upload_item__isnull=True, provider=provider, request_fingerprint=fingerprint,
                                         status="succeeded", expires_at__gt=now).order_by("-retrieved_at").first()
    if saved:
        return [SearchResult(**r) for r in saved.raw_response["results"]], saved
    try:
        if source == "stanford":
            slug = re.sub(r"[^a-z0-9]+", "-", query.casefold()).strip("-")
            results = []
            if slug and re.fullmatch(r"[a-z0-9-]+", slug):
                path = SEP + "entries/" + slug + "/"
                parser = PageTitle()
                try:
                    parser.feed(fetch(path).decode("utf-8", errors="replace"))
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 404:
                        raise
                name = " ".join(parser.title.replace("(Stanford Encyclopedia of Philosophy)", "").split())
                if name and query.casefold() == name.casefold():
                    results = [SearchResult(url=path, title=name, snippet="斯坦福哲学百科词条，可打开核对概念和参考文献。")]
        elif source == "wikidata":
            import json
            lang = "zh" if re.search(r"[\u3400-\u9fff]", query) else "en"
            values = json.loads(fetch(WIKIDATA+"w/api.php", action="wbsearchentities", search=query, language=lang,
                                      uselang=lang, format="json", limit=limit))
            if not isinstance(values.get("search"), list):
                raise ValueError("invalid entity search response")
            results = [SearchResult(url=WIKIDATA+"wiki/"+r["id"], title=str(r.get("label") or r["id"]),
                snippet=str(r.get("description") or "查看同名条目的说明和标识。"))
                for r in values["search"] if re.fullmatch(r"Q[1-9][0-9]*", str(r.get("id", "")))]
        else:
            raise ValueError("unknown reference source")
    except (httpx.HTTPError, ValueError) as exc:
        raise WebSearchError("provider_unavailable", "这个资料源暂时未能返回结果。可以换一个来源。") from exc
    record = SourceRecord.objects.create(provider=provider, operation="search", query={"query":query, "limit":limit},
        request_fingerprint=fingerprint, raw_response={"results":[r.__dict__ for r in results],"snippet_is_discovery_only":True},
        provider_version="reference-v1", retrieved_at=now, expires_at=now+timedelta(hours=12 if results else 1), status="succeeded")
    return results, record

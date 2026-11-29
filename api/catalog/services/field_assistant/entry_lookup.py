"""Read a single named entry and retain only cataloguing fields."""
from datetime import timedelta
from html.parser import HTMLParser
import re
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from catalog.contracts.identifiers import isbn13_from_10, normalize_isbn, valid_isbn
from catalog.services.knowledge_sources import digest
from ingestion.models import SourceRecord

DOUBAN = "https://book.douban.com/"
BAIKE = "https://baike.baidu.com/"
LABELS = {"出版社": "publisher", "出版年": "publication_date", "出版时间": "publication_date",
          "ISBN": "isbn", "统一书号": "book_number", "译者": "translators", "作者": "authors", "版次": "edition"}
META = {"og:title":"title","book:isbn":"isbn","book:author":"authors","book:translator":"translators"}
HEADERS = {"User-Agent":"SocialTheoryLibrary/1.0 (cataloguing reference lookup)"}


class EntryFields(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.info = []
        self.depth = 0
        self.info_finished = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            key = a.get("property") or a.get("name")
            if key in {*META, "og:type", "description", "og:description"} and a.get("content"):
                self.meta.setdefault(key, []).append(a["content"].strip()[:512])
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif a.get("id") == "info":
                self.depth = 1
        if self.depth and tag == "br":
            self.info.append("\n")

    def handle_endtag(self, tag):
        if self.depth and tag == "div":
            self.depth -= 1
            if not self.depth:
                self.info_finished = True

    def handle_data(self, value):
        if self.depth:
            self.info.append(" ".join(value.split())+" " if value.strip() else "")

    def book(self):
        fields = {field: " / ".join(dict.fromkeys(self.meta.get(key, []))) for key, field in META.items() if self.meta.get(key)}
        for line in "".join(self.info).splitlines():
            name, sep, value = line.replace("：", ":").partition(":")
            if sep and value.strip() and name.strip() in LABELS:
                fields.setdefault(LABELS[name.strip()], value.strip()[:300])
        return fields


def target(source, query):
    if source not in {"douban", "baidu"}:
        raise ValidationError("请选择豆瓣读书或百度百科的具体词条。")
    query = query.strip()
    if source == "douban":
        isbn = normalize_isbn(query)
        if valid_isbn(isbn):
            return DOUBAN + "isbn/" + isbn + "/", isbn
        if re.fullmatch(r"[1-9][0-9]{3,11}", query) and len(query) not in (10, 13):
            return DOUBAN + "subject/" + query + "/", ""
        if re.fullmatch(r"https://book\.douban\.com/subject/[1-9][0-9]*/?", query):
            return query.rstrip("/") + "/", ""
        if query.startswith(("https:", "http:")):
            raise ValidationError("请粘贴豆瓣读书的图书条目链接。")
        return "", ""
    if query.startswith(("https:", "http:")):
        if not re.fullmatch(r"https://baike\.baidu\.com/item/[^/?#]+(?:/[0-9]+)?/?", query):
            raise ValidationError("请粘贴百度百科的词条链接。")
        return query, ""
    if not query or any(c in query for c in "/?#") or len(query) > 120:
        raise ValidationError("请输入一个具体词条名，例如“费孝通”。")
    return BAIKE + "item/" + quote(query, safe=""), ""


def same_entry_redirect(source, previous, destination):
    current, target_url = urlsplit(previous), urlsplit(destination)
    if (target_url.scheme != "https" or target_url.netloc != current.netloc
            or target_url.query or target_url.fragment):
        return False
    current_path, target_path = current.path.rstrip("/"), target_url.path.rstrip("/")
    if source == "douban":
        return bool(re.fullmatch(r"/subject/[0-9]+", target_path)
                    and (current_path.startswith("/isbn/") or target_path == current_path))
    initial, next_entry = current_path.split("/"), target_path.split("/")
    if len(next_entry) not in (3, 4) or next_entry[1] != "item":
        return False
    if len(next_entry) == 4 and not next_entry[3].isdigit():
        return False
    return (unquote(initial[2]) == unquote(next_entry[2])
            and (len(initial) == 3 or initial[3:] == next_entry[3:]))


def read_entry(source, url):
    parser = EntryFields()
    for _ in range(3):
        with httpx.stream("GET", url, headers=HEADERS, timeout=3.5, follow_redirects=False, trust_env=False) as res:
            if 300 <= res.status_code < 400:
                next_url = urljoin(url, res.headers.get("location",""))
                if not same_entry_redirect(source, url, next_url):
                    break
                url = next_url
                continue
            res.raise_for_status()
            import codecs
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            used = 0
            for chunk in res.iter_bytes():
                used += len(chunk)
                if used > 512000:
                    break
                parser.feed(decoder.decode(chunk))
                if parser.info_finished or source == "baidu" and parser.meta.get("og:title") and parser.meta.get("description"):
                    break
            return url, parser
    raise ValueError("entry unavailable")


def lookup_entry(source, query):
    url, isbn = target(source, query)
    if not url:
        return {"state":"choose_entry","results":[], "entry_url":"",
                "message":"请填写 ISBN 或豆瓣读书的条目链接，以便核对指定版本。"}
    fp = digest(["entry-metadata-v2-exact", source, url])
    now = timezone.now()
    provider = "curation:"+source
    saved = SourceRecord.objects.filter(provider=provider, request_fingerprint=fp, status="succeeded",
                                         expires_at__gt=now).order_by("-retrieved_at").first()
    if saved:
        return {**saved.raw_response, "source_record_id": str(saved.pk)}
    try:
        url, page = read_entry(source, url)
    except (httpx.HTTPError, ValueError):
        return {"state":"source_unavailable","results":[],"entry_url":url,
                "message":"这个站点暂时未返回词条资料。可以打开原页核对。"}
    if source == "douban":
        fields = page.book()
        actual = normalize_isbn(fields.get("isbn"))
        expected = isbn13_from_10(isbn) if len(isbn)==10 else isbn
        if len(actual)==10 and valid_isbn(actual):
            actual = isbn13_from_10(actual)
        if page.meta.get("og:type") != ["book"] or not fields.get("title") or expected and actual != expected:
            return {"state":"unverified_entry","results":[],"entry_url":url,"message":"未能确认书名或这个版本的 ISBN。请打开原页核对。"}
        name, snippet = fields["title"], ""
    else:
        name = (page.meta.get("og:title") or [""])[0].removesuffix("_百度百科")
        normalized_name = re.split(r"[（(]", name)[0].strip().casefold()
        requested = unquote(urlsplit(target(source,query)[0]).path.split("/")[2])
        if not name or normalized_name != re.split(r"[（(]", requested)[0].strip().casefold() or "验证码" in name:
            return {"state":"unverified_entry","results":[],"entry_url":url,"message":"未能确认这个词条的名称。请打开原页核对。"}
        snippet = (page.meta.get("description") or page.meta.get("og:description") or [""])[0][:120]
        fields = {"entry_name":name}
    payload = {"state":"matched","entry_url":url,"results":[{"url":url,"title":name,"snippet":snippet,"fields":fields}]}
    record = SourceRecord.objects.create(provider=provider,operation="entry",query={"entry":target(source,query)[0]},
        request_fingerprint=fp,raw_response=payload,retrieved_at=now,expires_at=now+timedelta(hours=24),status="succeeded")
    return {**payload,"source_record_id":str(record.pk)}

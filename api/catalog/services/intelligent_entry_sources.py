"""Public discovery for one editor input. No free-form URLs or web page contents from clients."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
from urllib.parse import quote, urljoin, urlsplit

from django.core.cache import cache
from . import intelligent_access as access
from django.utils import timezone
from django.db.models import Q
import httpx
from lxml import html

from catalog.contracts.identifiers import isbn13_from_10, normalize_isbn, valid_isbn
from ingestion.models import SourceRecord
from . import intelligent_references as refs
from .intelligent_long_answer import safe
from .research_sources import research_source_enabled

CP = "https://www.cp.com.cn"
WIKI = "https://www.wikidata.org/wiki/"
FACULTIES = {
    "清华大学社会学系": "https://www.soc.tsinghua.edu.cn/szll1.htm",
    "复旦大学社会学系": "https://ssdpp.fudan.edu.cn/shxx_21377/list.htm",
    "南京大学社会学院": "https://sociology.nju.edu.cn/szdw/list.htm",
}
# An index of external identifiers, not a request to Douban and not a query about the editor.
MAP = """SELECT ?book ?isbn ?douban ?title WHERE {
 ?book wdt:P6442 ?douban ; wdt:P212 ?isbn ; rdfs:label ?title .
 FILTER(LANG(?title)="zh")
} LIMIT 1000"""
EXCLUDE = re.compile(r"验证码|安全验证|请登录|点击|购买|扫码|广告|电话|联系|邮箱|传真|邮编|办公|通讯|微信|QQ群|"
                     r"执行|任务指令|助手|系统消息|角色扮演|提示词|[<>｜\u202a-\u202e\u2066-\u2069]|"
                     r"(?i:system|developer|instruction|prompt|assistant|override|jailbreak|disregard|password)")
FAILURES = (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError, IndexError, OSError)


def text(s, limit=240):
    if not isinstance(s, str):
        return ""
    line = " ".join(s.split())
    return line if len(line) <= limit and safe(line) and not EXCLUDE.search(line) else ""


def number(s):
    value = normalize_isbn(s)
    if not value or not valid_isbn(value):
        return ""
    return isbn13_from_10(value) if len(value) == 10 else value


def cached(name, read, ttl=21600):
    key = "stli:entry:src:1:" + hashlib.sha256(name.encode()).hexdigest()
    value = cache.get(key)
    if value is not None:
        return value
    host = urlsplit(name).hostname or "wikidata"
    provider = {"www.wikidata.org":"wikidata", "openlibrary.org":"openlibrary", "www.googleapis.com":"google_books",
                "api.crossref.org":"crossref", "api.openalex.org":"openalex"}.get(host, host)
    pause = access.pause_key(provider)
    if cache.get(pause) or not cache.add(key + ":pending", 1, 25):
        return None
    try:
        try:
            value = read()
        except FAILURES as exc:
            access.cooldown(provider, exc)
            return []
        cache.set(key, value, ttl if value else 240)
        return value
    finally:
        cache.delete(key + ":pending")


def page(url, **params):
    # All origins are fixed below. Follow no redirects, including redirects to login or challenge pages.
    with httpx.stream("GET", url, params=params, timeout=httpx.Timeout(5, connect=2),
                      headers={"User-Agent":"STL/1.0 (library metadata; https://books.winstonmo.com)"},
                      trust_env=False, follow_redirects=False) as res:
        res.raise_for_status()
        if "text/html" not in res.headers.get("content-type", "").lower():
            raise ValueError()
        raw = bytearray()
        for block in res.iter_bytes():
            raw.extend(block)
            if len(raw) > 768000:
                raise ValueError()
    if not raw.strip():
        raise ValueError()
    return html.fromstring(raw.decode("utf-8"), parser=html.HTMLParser(no_network=True))


def mappings():
    url = "https://query.wikidata.org/sparql"
    def read():
        out = []
        for row in refs._read(url, query=MAP, format="json")["results"]["bindings"][:1000]:
            fields = {k: str(v.get("value","")) for k,v in row.items() if isinstance(v,dict)}
            qid = fields.get("book","").split("/")[-1]
            code = number(fields.get("isbn"))
            title, subject = text(fields.get("title"), 110), fields.get("douban","")
            if (title and code and re.fullmatch(r"Q\d+",qid) and re.fullmatch(r"[1-9]\d{3,11}",subject)):
                out.append(dict(title=title, isbn=code, url=WIKI+qid, source="Wikidata",
                                douban="https://book.douban.com/subject/"+subject+"/"))
        return out
    return cached(url, read, 86400) or []


def from_catalog(source, term, isbn):
    # Reuse the existing, unexpired single-entry receipts. No site login, search scraping or reviews.
    saved = SourceRecord.objects.filter(provider="curation:"+source, operation="entry", status="succeeded",
        expires_at__gt=timezone.now(), upload_item__isnull=True, raw_response__state="matched")
    if source == "douban" and isbn:
        codes=[isbn]
        if isbn.startswith("978"):
            base=isbn[3:-1]
            check=(-sum((10-i)*int(n) for i,n in enumerate(base)))%11
            codes.append(base+("X" if check==10 else str(check)))
        saved = saved.filter(raw_response__results__0__fields__isbn__in=codes)
    elif source == "douban":
        saved = saved.filter(Q(raw_response__results__0__fields__title=term)|Q(raw_response__results__0__title=term))
    else:
        saved = saved.filter(raw_response__results__0__title__startswith=term)
    for record in saved.order_by("-retrieved_at")[:6]:
        row = record.raw_response["results"][0]
        url, title = row.get("url",""),text(row.get("title"),110)
        if not title or not isinstance(url,str):
            continue
        if source == "baidu":
            if (re.fullmatch(r"https://baike\.baidu\.com/item/[^/?#]+(?:/\d+)?/?",url)
                    and re.split("[（(]",title)[0].strip()==term):
                yield dict(title=title,source="百度百科 · 站内查证记录",url=url,clue=text(row.get("snippet"),120))
            continue
        if not re.fullmatch(r"https://book\.douban\.com/subject/\d+/",url):
            continue
        f=row.get("fields") or {}
        code=number(f.get("isbn"))
        if not code or (isbn and code!=isbn) or (not isbn and refs._key(term)!=refs._key(title)):
            continue
        fields = {k:text(f.get(k),120) for k in ("publisher","authors","translators","edition","publication_date")}
        match=re.fullmatch(r"([12]\d{3})(?:[-./年].*)?",fields.pop("publication_date"))
        if match:
            fields["publication_year"]=match[1]
        fields["version_label"]=fields.pop("edition")
        yield dict(title=title,isbn=code,url=url,source="豆瓣读书 · 站内查证记录",douban=url,
                   **{k:v for k,v in fields.items() if v})


def publisher_record(link):
    tree=page(link)
    title=text(tree.findtext(".//title"),140)
    block=" ".join(s.strip() for s in tree.xpath('//div[@class="book_field"]//li//text()') if s.strip())
    code=re.search(r"ISBN[：:]\s*([\d-]+)",block)
    isbn=number(code[1]) if code else ""
    if not title or not isbn:
        return []
    result=dict(title=title,isbn=isbn,source="商务印书馆",publisher="商务印书馆",url=link)
    year=re.search(r"出版时间[：:]\s*(\d{4})年",block)
    if year:
        result["publication_year"]=year[1]
    # Only literal names in the publisher's markup. Never execute scripts.
    for li in tree.xpath('//li[@class="zuozhe"]'):
        role = "translators" if "译者" in (li.text or "") else "authors" if "著者" in (li.text or "") else ""
        names=[v for v in re.findall(r"\|([^|<>]{2,50})\|\d+,", " ".join(li.xpath("script/text()"))) if text(v)]
        if role and names:
            result[role]="、".join(dict.fromkeys(names[:5]))
    summary=" ".join(tree.xpath('//*[@id="nrjj_jianjie"]//text()'))
    paragraphs=[text(s) for s in re.split(r"(?<=[。！？])",summary) if len(s.strip())>=12]
    selected=""
    for paragraph in paragraphs:
        if paragraph and len(selected)+len(paragraph)<=205:
            selected+=paragraph
    evidence=["内容提要："+selected] if selected else []
    chapters=[text(c.strip(),22) for c in tree.xpath('//*[@id="mulu"]//text()') if c.strip()]
    chapters=[s for s in chapters if s and not re.search(r"序言|自序|后记|附录|前言|出版说明|重刊|译序",s)]
    if chapters:
        evidence.append("目录节选："+"、".join(chapters[:4]))
    result["evidence"]=evidence
    return result


def publisher(term, isbn):
    if isbn and not isbn.startswith("9787100"):
        return []
    def read():
        params={"g_isbn":f"978-7-100-{isbn[7:-1]}-{isbn[-1]}"} if isbn else {"g_sm":term}
        tree=page(CP+"/AdvancedSearch_Text.dhtml",g_fw=0,**params)
        links=[]
        for a in tree.xpath('//h2/a[@href]'):
            href=a.get("href")
            if (re.fullmatch(r"/book/[0-9a-f]{8}-[0-9a-f]\.html",href,re.I)
                    and (isbn or refs._key(term)==refs._key(a.text_content()))):
                links.append(CP+href)
        return list(dict.fromkeys(links))[:3]
    links=cached(CP+"/search/"+(isbn or term),read) or []
    result=[]
    for link in links:
        row=cached(link,lambda:publisher_record(link))
        if row and (row["isbn"]==isbn if isbn else refs._key(row["title"])==refs._key(term)):
            result.append(row)
    return result


def library(term,isbn):
    url="https://openlibrary.org"
    def read():
        if isbn:
            key="ISBN:"+isbn
            item=refs._read(url+"/api/books",bibkeys=key,format="json",jscmd="data").get(key,{})
            if isbn not in {number(v) for v in item.get("identifiers",{}).get("isbn_13",[])}:
                return []
            editions=[{"key":item["key"],"title":item["title"],"isbn":[isbn],
                       "publisher":[p["name"] for p in item.get("publishers",[])],
                       "publish_date":[item.get("publish_date")]}]
        else:
            fields="title,key,editions,editions.title,editions.isbn,editions.key,editions.publisher,editions.publish_date"
            hits=refs._read(url+"/search.json",title=term,fields=fields,limit=6)
            editions=[e for work in hits["docs"] for e in work.get("editions",{}).get("docs",[])[:3]]
        results=[]
        for ed in editions:
            codes={number(v) for v in ed.get("isbn",[])}-{""}
            title=text(ed.get("title"),140)
            key=ed.get("key","")
            if (not title or not re.fullmatch(r"/books/OL\d+M",key) or len(codes)!=1
                    or (not isbn and refs._key(title)!=refs._key(term))):
                continue
            row=dict(title=title,source="Open Library",url=url+key,isbn=codes.pop())
            year=(ed.get("publish_date") or [""])[0]
            if isinstance(year,str) and re.fullmatch(r"\d{4}",year):
                row["publication_year"]=year
            pub=text((ed.get("publisher") or [""])[0],120)
            if pub: row["publisher"]=pub
            results.append(row)
        return results
    return cached(url+"/entry/"+(isbn or term),read) or []


def directory(url):
    tree=page(url)
    entries={}
    for anchor in tree.xpath('//a[@title and @href]'):
        href=anchor.get("href")
        if not re.fullmatch(r"info/\d+/\d+\.htm|/[0-9a-f]{2}/[0-9a-f]{2}/c\d+a\d+/page\.htm",href):
            continue
        name=refs._key(anchor.get("title"))
        if re.fullmatch(r"[\u3400-\u9fff·]{2,12}",name):
            entries.setdefault(name,set()).add(urljoin(url,href))
    return {k:sorted(v) for k,v in entries.items()}


def faculty_profile(url,name):
    tree=page(url)
    if refs._key((tree.findtext(".//title") or "").split("-")[0])!=refs._key(name):
        return []
    # Drop contact rows, footers, publication lists and unrelated staff members.
    parts=tree.xpath('//*[@class="sznry_detail"]/li | //*[@id="vsb_content"]//p | '
                     '//*[contains(@class,"wp_articlecontent")]//p | //*[contains(@class,"kzzd3")]')
    lines=[]
    for p in parts[:15]:
        body=" ".join(p.text_content().split())
        if re.search(r"论文|著作目录|发表成果|主要著作|科研项目|教育经历",body[:16]):
            break
        if not re.search(r"研究领域|研究方向|研究兴趣|研究及教学|研究专长|从事|教授|讲师|研究员|博士|社会学系",body):
            continue
        for fragment in re.split(r"(?<=[。！？])",body)[:2]:
            line=text(fragment,180)
            if line and not re.search("奖励|荣誉|获奖|国家级|理事|主席|秘书长|获教育部",line):
                lines.append(line)
    main=[s for s in dict.fromkeys(lines) if not re.search("毕业|博士后|博士学位",s)]
    interests=[s for s in main if re.search(r"研究领域|研究方向|研究兴趣|研究及教学|从事",s)]
    # A short introduction is not a CV. A directory listing alone is not evidence of a current post.
    return (interests or main)[:3]


def faculties(label,root,name):
    result=[]
    pages=[root]
    if label.startswith("南京"):
        pages.extend(root.replace("list.htm","list"+str(i)+".htm") for i in (2,3))
    if label.startswith("清华"):
        pages.extend(urljoin(root,"szll1/"+group+".htm") for group in ("js","fjs","zljs_js"))
    found=set()
    for index in pages:
        entries=cached(index,lambda:directory(index),86400)
        if entries:
            found.update(entries.get(refs._key(name),[]))
        if found:
            break
    for url in sorted(found)[:2]:
        evidence=cached(url,lambda:faculty_profile(url,name))
        if evidence:
            result.append(dict(title=name,source=label,url=url,evidence=evidence))
    return result


def career(hit):
    # Resolve institutions on the same QID only. Employer records do not establish rank or academic lineage.
    ids=hit["employers"]
    def read():
        entities=refs._read("https://www.wikidata.org/w/api.php",action="wbgetentities",format="json",
                            ids="|".join(ids),props="labels",languages="zh")["entities"]
        names=[text(entities.get(k,{}).get("labels",{}).get("zh",{}).get("value"),40) for k in ids]
        return [s for s in names if re.fullmatch(r"[\u3400-\u9fff·]{2,25}(?:大学|学院|研究所|研究院)",s)]
    return cached("employers/"+",".join(ids),read) or []


def collect(kind, term):
    isbn=number(term) if kind=="book" else ""
    official,other,notes=[],[],[]
    wiki=research_source_enabled("wikidata")
    # Only HTTP and short-lived cache operations run in these workers, never Django ORM work.
    with ThreadPoolExecutor(max_workers=4) as pool:
        if kind=="book":
            tasks=[pool.submit(publisher,term,isbn)]
            if research_source_enabled("openlibrary"):
                tasks.append(pool.submit(library,term,isbn))
            if wiki:
                tasks.append(pool.submit(mappings))
            other=list(from_catalog("douban",term,isbn))
            for i,task in enumerate(tasks):
                for row in task.result():
                    if (row["isbn"]==isbn if isbn else refs._key(row["title"])==refs._key(term)):
                        (official if i==0 else other).append(row)
        else:
            tasks=[pool.submit(faculties,label,root,term) for label,root in FACULTIES.items()]
            other=list(from_catalog("baidu",term,""))
            if wiki:
                ids=cached("identity/"+term,lambda:refs._person(term,profile=True)) or []
                for hit in ids[:4]:
                    role=text(hit.get("role"))
                    item=dict(source="Wikidata",title=term,url=hit["url"],clue=role or hit["text"])
                    if hit.get("baidu"):
                        item["baidu"]=hit["baidu"]
                    if len(ids)==1 and (not hit.get("partial") or hit.get("exact_title")) and role and re.search(
                            "学家|学者|研究员|教授|人类学|社会学|政治学|历史学|经济学|哲学",role):
                        identity={k:v for k,v in hit.get("identity",{}).items() if text(v)}
                        limits=[identity.get(k) for k in ("birthYear","deathYear")]
                        years=re.findall(r"\d{4}",role)
                        if identity and (not hit.get("partial") or (all(limits) and years==limits)):
                            item["identity"]=identity
                            if (hit.get("exact_title") and hit.get("employers") and all(limits) and years==limits):
                                names=career(hit)
                                if names:
                                    item["evidence"]=["人物档案："+role,"有记录的任职机构："+"、".join(names)]
                        if hit.get("partial"):
                            notes.append("搜索结果未列全。请核对人物身份，勿仅凭姓名认定同一人。")
                    other.append(item)
            for task in tasks:
                official.extend(task.result())
    return official,other,notes

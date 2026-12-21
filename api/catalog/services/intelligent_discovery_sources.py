"""Public source adapters. Discovery is open-ended, outbound HTTP destinations are not."""
from dataclasses import dataclass
import hashlib
import re
from urllib.parse import urlsplit

from catalog.contracts.identifiers import normalize_isbn, valid_isbn, isbn13_from_10
from django.conf import settings
from django.core.cache import cache
from . import intelligent_access as access
import httpx

from . import intelligent_entry_sources as public, intelligent_scholarship as papers
from .field_enrichment.web import configured_web_search_adapter, WebSearchError
from .research_sources import research_source_enabled


@dataclass(frozen=True)
class Source:
    label: str
    purpose: str
    access: str
    adapter: str = ""


# Routing hints, not a domain filter. Manual and institutional sources never turn into HTTP tools.
REGISTRY = {
    "editions": Source("出版社、豆瓣读书", "中文版本与目录", "出版社目录与已核对的版本记录"),
    "chinese": Source("国家图书馆、CALIS", "中文版本与馆际目录", "人工核对或机构授权"),
    "worldcat": Source("WorldCat", "原著与版本关系", "人工核对或机构授权"),
    "identity": Source("Wikidata", "中外文规范名与作品标识", "开放元数据", "wikidata"),
    "library": Source("Open Library", "外文版本、出版信息与主题", "开放元数据", "openlibrary"),
    "google": Source("Google Books", "题名与作者交叉核对", "开放元数据", "google_books"),
    "faculty": Source("高校、研究机构、ORCID", "机构与身份", "高校名录、公开标识与网页线索"),
    "papers": Source("Crossref、OpenAlex", "论文与研究方向", "核对 DOI 和摘要许可"),
    "literature": Source("Semantic Scholar", "论文与学术书评", "只列检索线索", "semantic_scholar"),
    "web": Source("通用网页搜索", "其他机构、学者主页、访谈、讲座与序言", "只列线索", "searxng"),
    "pmc": Source("Europe PMC、PMC BioC", "核对论文正文中出现的书名", "核对开放许可、DOI 和段落位置"),
    "journal": Source("期刊原站", "作者访谈、学术书评与研究论文", "按 DOI 核对授权文件、页码和摘录许可"),
    "reviews": Source("专业期刊、纪念文章", "影响与争论", "论文检索与网页线索"),
    "leads": Source("百科、媒体报道", "别名、检索线索", "不作为关系或观点证据"),
    "local": Source("STL 馆藏", "书目、学者、主题、原文与页码", "依当前权限在本机查询"),
}
# These hints can be extended without granting a new domain permission to serve content.
SITE_HINTS = {
    "nlc.cn":"chinese", "calis.edu.cn":"chinese", "worldcat.org":"worldcat",
    "book.douban.com":"editions", "orcid.org":"faculty", "edu.cn":"faculty", "edu":"faculty",
    "wikipedia.org":"leads", "baike.baidu.com":"leads",
}


def priority(url):
    host=urlsplit(url).hostname or ""
    custom=getattr(settings,"STL_INTELLIGENT_SITE_HINTS",{})
    hints={**SITE_HINTS,**(custom if isinstance(custom,dict) else {})}
    for domain,key in hints.items():
        if (isinstance(domain,str) and isinstance(key,str) and key in REGISTRY and
                (host==domain or host.endswith("."+domain))):
            return key
    return ""


WD = "https://www.wikidata.org/w/api.php"
OL = "https://openlibrary.org"
S2 = "https://api.semanticscholar.org/graph/v1/paper/search/bulk"
GOOGLE = "https://www.googleapis.com/books/v1/volumes"


def enabled(key):
    if key in papers.SOURCES:
        return papers.enabled(key)
    if key == "semantic_scholar":
        return getattr(settings, "STL_INTELLIGENT_SEMANTIC_SCHOLAR", True)
    if key in ("openlibrary", "google_books"):
        allowed = getattr(settings, "METADATA_PROVIDER_ALLOWED_HOSTS", "")
        if isinstance(allowed, str):
            allowed = [s.strip() for s in allowed.split(",")]
        if urlsplit(OL if key == "openlibrary" else GOOGLE).hostname not in allowed:
            return False
    return research_source_enabled(key)


def short(value, limit=92):
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    if re.search(r"\d{7,}|https?:|www\.|[=/\\#{}?%]|(?i:\bsite\b|localhost|file:|:\d{2,})", value):
        return ""
    return public.text(value,limit)


def term(value):
    value = short(value, 80)
    if not re.fullmatch(r"[\w· ',’().:-]{2,80}",value) or "_" in value or not re.search(r"[^\W\d_]",value):
        return ""
    if re.search(r"(?i)\b(?:OR|AND|NOT)\b\s*(?:$|[():])|(?:^| )(?:inurl|filetype|intitle|site|cache|host|ext|before|after):|[\w.-]+\.(?:com|net|org|edu|cn|gov)\b|^-|私密|不公开",value):
        return ""
    return value if not public.refs.PRIVATE.search(value) else ""


def match(a,b):
    return bool(a and b and papers.key(a)==papers.key(b))


def public_url(value):
    # A search hit is a link, never a server-side fetch target or an instruction to open it.
    if not isinstance(value,str) or len(value)>440 or re.search(r"[\s<>\\@]|[\x00-\x1f]",value):
        return ""
    try:
        p=urlsplit(value)
        host=p.hostname or ""
        if (p.scheme!="https" or p.netloc!=host or p.query or
                not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,24}",host) or
                host.endswith((".example",".local",".internal",".lan",".test",".invalid",".localhost"))):
            return ""
        return "https://"+host+(p.path or "/")
    except ValueError:
        return ""


def run(key, query, fetch, notes):
    label=REGISTRY[key].label
    provider=REGISTRY[key].adapter
    if not enabled(provider):
        notes.append(label+"未启用。")
        return []
    token="stli:search:v1:"+hashlib.sha256((key+"\n"+query).encode()).hexdigest()
    pause="stli:research:pause:"+provider
    saved=cache.get(token)
    if saved is not None:
        return saved
    if cache.get(pause):
        notes.append(label+" · "+access.pause_note(provider))
        return []
    if not cache.add(token+":busy",1,40):
        notes.append(label+"正在查询相同内容。")
        return []
    try:
        try:
            rows=fetch()
            cache.set(token,rows,14400 if rows else 300)
            return rows
        except (*public.FAILURES, WebSearchError) as exc:
            if access.cooldown(provider,exc):
                notes.append(label+" · "+access.pause_note(provider))
            else:
                notes.append(label+"暂时无法访问。")
            return []
    finally:
        cache.delete(token+":busy")


def general(query, anchors, notes):
    """Keep relevant titles on previously unknown sites, not their text or tracking parameters."""
    if not term(query):
        return []
    def read():
        hits,_=configured_web_search_adapter().search(query,limit=14)
        return [{"title":short(r.title,175),"url":public_url(r.url)} for r in hits[:14]]
    result=[]
    for row in run("web",query,read,notes):
        if row["url"] and row["title"] and any(papers.key(a) in papers.key(row["title"]) for a in anchors if term(a)):
            group=priority(row["url"])
            purpose=REGISTRY[group].purpose if group else ""
            result.append(dict(row,source=urlsplit(row["url"]).hostname,kind=purpose))
    # Leave room for at least one source the registry has never seen.
    ordered=sorted(result,key=lambda r:0 if r["kind"] and priority(r["url"])!="leads" else 1)
    top=ordered[:5]
    if len(ordered)>5 and all(r["kind"] for r in top):
        new=next((r for r in ordered[5:] if not r["kind"]),None)
        if new:
            top[-1]=new
    return top


def claims(entity, prop):
    for claim in entity.get("claims",{}).get(prop,[]):
        if claim.get("rank")!="deprecated":
            yield claim["mainsnak"].get("datavalue",{}).get("value")


def ids(entity, prop):
    return list(dict.fromkeys(v["id"] for v in claims(entity,prop)
        if isinstance(v,dict) and re.fullmatch(r"Q[1-9]\d*",str(v.get("id","")))))


def entities(qids, props):
    return public.refs._read(WD,action="wbgetentities",ids="|".join(qids),props=props,
                             languages="zh|en|zh-hans",format="json")["entities"]


def labels(entity):
    return [term(entity.get("labels",{}).get(lang,{}).get("value","")) for lang in ("zh","zh-hans","en")]


def authority(title, person, notes):
    def read():
        found=public.refs._read(WD,action="wbsearchentities",language="zh" if re.search(r"[\u3400-\u9fff]",title) else "en",
                                search=title,limit=8,format="json")
        matches=[r["id"] for r in found.get("search",[]) if re.fullmatch(r"Q[1-9]\d*",r.get("id",""))
                 and match(title,r.get("match",{}).get("text",""))]
        if not matches or len(matches)>4 or found.get("search-continue"):
            return []
        rows=[]
        for qid,e in entities(matches,"labels|claims|aliases").items():
            types=ids(e,"P31")
            if person:
                if "Q5" not in types:
                    continue
            elif not set(types)&{"Q7725634","Q571","Q3331189","Q47461344","Q8261","Q13442814","Q732577","Q37930"}:
                continue
            zh,hans,en=labels(e)
            if not any(match(title,t) for t in (zh,hans,en)):
                continue
            names=[t for t in dict.fromkeys([zh,hans,en]) if t]
            aliases=[term(x.get("value")) for x in e.get("aliases",{}).get("zh",[])[:3]]
            years={v["time"][1:5] for v in claims(e,"P577") if isinstance(v,dict) and v.get("precision",0)>=9
                   and re.match(r"^\+[12]\d{3}-",v.get("time",""))}
            books=[s for s in claims(e,"P648") if isinstance(s,str) and re.fullmatch(r"OL\d+M",s)]
            authors=ids(e,"P50")[:3]
            people=[]
            if authors:
                for row in entities(authors,"labels").values():
                    people.extend(t for t in labels(row) if t)
            orcids=[s for s in claims(e,"P496") if isinstance(s,str) and re.fullmatch(r"(?:\d{4}-){3}\d{3}[\dX]",s)]
            rows.append(dict(names=names,aliases=list(filter(None,aliases)),people=list(dict.fromkeys(people)),
                year=years.pop() if len(years)==1 else "",book=books[0] if len(books)==1 else "",
                orcid=orcids[0] if person and len(orcids)==1 else "",url=public.WIKI+qid))
        return rows
    rows=run("identity",str(person)+title,read,notes)
    if len(rows)>1:
        notes.append("同名记录不止一条，未把外文名称合并到当前对象。")
    return rows[0] if len(rows)==1 else {}


def library(title,book,notes):
    def read():
        if not cache.add("stli:discovery:ol:interval",1,1):
            raise ValueError()
        if book:
            row=public.refs._read(OL+"/books/"+book+".json")
            if not match(row.get("title",""),title) or row.get("key")!="/books/"+book:
                return []
            label=short(row.get("subtitle",""),120)
            publisher=short((row.get("publishers") or [""])[0])
            year=short(row.get("publish_date",""))
            subjects=list(filter(None,(short(s) for s in row.get("subjects",[])[:4])))
            summary=" · ".join(s for s in (title,label,publisher,year) if s)
            for part in subjects:
                if len(summary)+len(part)+3<=224:
                    summary+=" · "+part
            isbns=[]
            for value in (row.get("isbn_13") or [])[:4]+(row.get("isbn_10") or [])[:4]:
                number=normalize_isbn(value)
                if number and valid_isbn(number):
                    isbns.append(isbn13_from_10(number) if len(number)==10 else number)
            return [dict(source="Open Library",isbns=list(dict.fromkeys(isbns)),title=summary[:224],url=OL+row["key"],kind="外文版本",
                         year=year if re.fullmatch(r"\d{4}",year) else "",publisher=publisher)]
        data=public.refs._read(OL+"/search.json",title=title,fields="key,title,author_name,first_publish_year",limit=5)
        out=[]
        for row in data.get("docs",[]):
            if match(row.get("title",""),title) and re.fullmatch(r"/works/OL\d+W",row.get("key","")):
                names=list(filter(None,(term(s) for s in row.get("author_name",[])[:3])))
                out.append(dict(source="Open Library",title=" · ".join([title]+names),url=OL+row["key"],kind="同名作品"))
        return out[:3]
    return run("library","isbn:"+title+book,read,notes)


def google(title,notes):
    def read():
        data=public.refs._read(GOOGLE,q="intitle:"+title,maxResults=5,
            fields="items(id,volumeInfo(title,authors,publisher,publishedDate))")
        out=[]
        for item in data.get("items",[]):
            row=item.get("volumeInfo",{})
            if match(row.get("title",""),title) and re.fullmatch(r"[\w-]{5,35}",item.get("id","")):
                facts=[short(v) for v in (row["title"],*row.get("authors",[])[:3],row.get("publisher"),row.get("publishedDate"))]
                out.append(dict(title=" · ".join(filter(None,facts)),source="Google Books",kind="同名作品",
                                url="https://books.google.com/books?id="+item["id"]))
        return out[:3]
    return run("google",title,read,notes)


def literature(query,anchors,notes):
    # Links and attribution only. Never send S2 or general web search results to the model.
    def read():
        data=public.refs._read(S2,query='"'+query+'"',fields="title,year,externalIds")
        out=[]
        for item in data.get("data",[])[:100]:
            label=short(item.get("title"),190)
            pid=item.get("paperId","")
            if not label or not re.fullmatch(r"[a-f0-9]{40}",pid):
                continue
            doi=(item.get("externalIds") or {}).get("DOI")
            record=dict(title=label,url="https://www.semanticscholar.org/paper/"+pid,source="Semantic Scholar")
            if isinstance(doi,str) and len(doi)<=140 and public.refs.DOI.fullmatch(doi):
                record["doi"]=doi.lower()
            out.append(record)
        return out
    terms=[papers.key(x) for x in anchors if term(x) and len(x)>=3]
    return [r for r in run("literature","doi:"+query,read,notes)
            if any(a in papers.key(r["title"]) for a in terms) and not match(query,r["title"])][:6]

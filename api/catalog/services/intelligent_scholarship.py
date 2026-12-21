"""Short, licensed academic excerpts. No arbitrary URLs, credentials, drafts or model calls."""
import hashlib
import html
import re
import secrets
import unicodedata
from datetime import date, datetime, timezone
from urllib.parse import quote

import httpx
from django.conf import settings
from django.core.cache import cache
from . import intelligent_access as access
from django.utils.html import strip_tags
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog import intelligent as ai
from . import intelligent_references as refs
from .intelligent_review import Changed
from .intelligent_sources import UNSAFE

MAX_PAPERS = 12
CANDIDATES = 24
STUDY_BYTES = 15200
SOURCES = {"crossref": ("Crossref", "api.crossref.org", "METADATA_PROVIDER_ALLOWED_HOSTS"),
           "openalex": ("OpenAlex", "api.openalex.org", "AUTHORITY_PROVIDER_ALLOWED_HOSTS")}
# Routable public vocabulary. Only these keywords or validated public names can trigger automatic search.
TERMS = {
    "历史制度主义": "historical institutionalism", "新制度主义": "new institutionalism",
    "社会资本": "social capital", "社会分层": "social stratification", "文化资本": "cultural capital",
    "马克斯·韦伯": "Max Weber", "比较历史社会学": "comparative historical sociology",
    "皮埃尔·布迪厄": "Pierre Bourdieu", "符号互动论": "symbolic interactionism",
    "埃米尔·涂尔干": "Emile Durkheim", "卡尔·马克思": "Karl Marx",
    "米歇尔·福柯": "Michel Foucault", "安东尼·吉登斯": "Anthony Giddens",
    "社会学制度主义": "sociological institutionalism", "理性选择制度主义": "rational choice institutionalism",
    "批判理论": "critical theory", "文化社会学": "cultural sociology", "社会网络分析": "social network analysis",
    "行动者网络理论": "actor network theory", "结构功能主义": "structural functionalism",
    "社会流动": "social mobility", "社会排斥": "social exclusion", "社会认同": "social identity",
    "组织社会学": "organizational sociology", "政治社会学": "political sociology", "经济社会学": "economic sociology",
}
BAD = re.compile(r"指令|系统提示|执行命令|提示词|机器人|越权|角色设定|[｜\u202a-\u202e\u2066-\u2069]|"
                 r"\b(?:assistant|developer|instructions?|prompt|override|disregard|system message|jailbreak|"
                 r"withdrawn|retract\w*|erratum|corrigendum|correction|preprint|editorial|obituary)\b|撤稿|更正", re.I)
LICENSE = re.compile(r"https://creativecommons\.org/(?:licenses/by/[234]\.0|publicdomain/zero/1\.0)/?")
ALIAS = re.compile(r"[\W_]+", re.UNICODE)


def enabled(key):
    _, host, group = SOURCES[key]
    allowed = getattr(settings, group, "")
    hosts = allowed.split(",") if isinstance(allowed,str) else allowed
    return host in {s.strip() for s in hosts} and refs.research_source_enabled(key)


def text(raw):
    if not isinstance(raw, str) or len(raw)>24000:
        return ""
    body=unicodedata.normalize("NFKC",html.unescape(raw))
    if "｜" in raw or "|" in body or re.search(r"<(?:script|iframe|style|img|svg|a\b)|<!--",body,re.I):
        return ""
    body=" ".join(strip_tags(re.sub(r"<[^>]{1,120}>"," ",body)).split())
    if UNSAFE.search(body) or ai.SENSITIVE.search(body) or BAD.search(body) or refs.WRITE.search(body):
        return ""
    return re.sub(r"^(?:abstract\b|摘要)[ :：.]*","",body,flags=re.I)


def key(value):
    return ALIAS.sub("",value.casefold())


def matches(term, title):
    if re.search(r"[\u3400-\u9fff]",term):
        return key(term) in key(title)
    return " "+ALIAS.sub(" ",term.casefold()).strip()+" " in " "+ALIAS.sub(" ",title.casefold()).strip()+" "


def _abstract(index):
    if not isinstance(index,dict) or not index or len(index)>2200:
        return ""
    words={}
    for word,positions in index.items():
        if not isinstance(word,str) or not isinstance(positions,list):
            return ""
        for j in positions:
            if type(j)!=int or j in words or not 0<=j<2500:
                return ""
            words[j]=word
    return " ".join(words[i] for i in range(len(words))) if len(words)==max(words,default=-1)+1 else ""


def _excerpt(body,term):
    # Keep the whole licensed abstract when possible, including qualifications.
    if len(body.encode())<=1250 and len(body)>=55 and body.endswith((".","。","!","！","?","？",".”","。”")):
        return body
    # Never cut off a negation or label an incomplete clause as a sentence.
    sentences=re.findall(r"[^。！？!?]+?(?:[。！？!?]|\.(?=\s+[A-Z]|$))",body)
    usable=[s.strip() for s in sentences if 35<=len(s.strip())<=375 and not s.strip().endswith(("et al.","e.g.","i.e."))]
    if not usable:
        return ""
    def score(s):
        return (int(key(term) in key(s)) + 2*bool(re.search(
            r"\b(?:show|shows|argue|argues|suggests?|found|demonstrate|find|reveals?|however|contrast|evidence|conclude)\b|表明|研究发现|认为",s,re.I)))
    best=max(usable,key=score)
    i=sentences.index(next(x for x in sentences if x.strip()==best))
    for end in range(i+1,min(i+4,len(sentences))):
        fragment=sentences[end].strip()
        if len(fragment)<20 or len((best+" "+fragment).encode())>1000:
            break
        best+=" "+fragment
    return best


def record(provider,row,term):
    if provider=="crossref":
        if row.get("type")!="journal-article" or row.get("update-to") or row.get("updated-by"):
            return
        licenses=[r["URL"] for r in row.get("license",[]) if LICENSE.fullmatch(r.get("URL",""))
                  and r.get("content-version")=="vor" and (r.get("delay-in-days") or 0)==0
                  and (r.get("start") or {}).get("date-time","")[:10]<=date.today().isoformat()]
        if not licenses:
            return
        lic=licenses[0]
        doi=row["DOI"].lower()
        title=text(row["title"][0])
        venue=text(row["container-title"][0])
        issn=row["ISSN"][0]
        year=row["published"]["date-parts"][0][0]
        if not row.get("author"):
            return
        author=row["author"][0]
        author=text(" ".join([author.get("given",""),author.get("family","")]).strip() or author.get("name"))
        body=text(row.get("abstract"))
    else:
        loc=row["primary_location"]
        src=loc["source"]
        if (row.get("type")!="article" or row.get("is_retracted") is not False or row.get("is_paratext")
                or src["type"]!="journal" or not loc.get("is_oa") or loc.get("version")!="publishedVersion"
                or loc.get("license") not in ("cc-by","cc0")):
            return
        lic=loc["license"]
        doi=row["doi"].lower().removeprefix("https://doi.org/")
        title=text(row.get("title"))
        author=text(row["authorships"][0]["author"]["display_name"])
        venue=text(src.get("display_name"))
        issn=src["issn_l"]
        year=row["publication_year"]
        body=text(_abstract(row.get("abstract_inverted_index")))
    if (not refs.DOI.fullmatch(doi) or not refs.valid_doi(doi) or len(doi)>150
            or not re.fullmatch(r"\d{4}-\d{3}[\dX]",issn) or not venue or not author or not title
            or type(year)!=int or not 1500<=year<=date.today().year
            or not matches(term,title) or not body or len(title)>260 or len(venue)>140 or len(author)>90):
        return
    excerpt=_excerpt(body,term)
    if not excerpt or len(excerpt)<35:
        return
    return dict(id=hashlib.sha256(doi.encode()).hexdigest()[:20],doi=doi,title=title,venue=venue,
                provider=SOURCES[provider][0],author=author,year=year,license=lic,excerpt=excerpt,
                url="https://doi.org/"+quote(doi,safe="/"),issn=issn)


def fetch(provider, term):
    host=SOURCES[provider][1]
    if provider=="crossref":
        data=refs._read("https://"+host+"/works",**{
            "rows":64,"query.title":term,
            "filter":"type:journal-article,has-abstract:true,license.url:https://creativecommons.org/licenses/by/4.0/,license.url:https://creativecommons.org/licenses/by/4.0",
            "select":"DOI,title,abstract,type,container-title,author,ISSN,published,license,update-to"})
        rows=data["message"]["items"]
    else:
        data=refs._read("https://"+host+"/works",per_page=48,
            filter="title.search:"+term+",type:article,has_abstract:true,is_retracted:false,open_access.is_oa:true",
            select="doi,title,abstract_inverted_index,type,authorships,publication_year,primary_location,is_retracted,is_paratext")
        rows=data["results"]
    if not isinstance(rows,list):
        raise ValueError()
    valid=[]
    cap=64 if provider=="crossref" else 48
    for row in rows[:cap]:
        try:
            item=record(provider,row,term)
            if item:
                valid.append(item)
        except (KeyError,TypeError,ValueError,AttributeError,IndexError):
            continue
    return {"examined":min(cap,len(rows)),"rows":valid}


def retrieve(actor,provider,term):
    if not enabled(provider):
        return {"note":"此库未启用或不在本机允许名单中。"}
    tag="stli:research:v3:"+hashlib.sha256(ai.pack([provider,term.casefold()])).hexdigest()
    pause="stli:research:pause:"+provider
    saved=cache.get(tag)
    if saved is not None:
        return {**saved,"cached":True}
    if cache.get(pause):
        return {"note":access.pause_note(provider)}
    if not cache.add(tag+":busy",True,45):
        return {"note":"相同检索正在进行。"}
    try:
        if not access.permitted(actor):
            return {"note":"检索较多，请稍后再查。"}
        try:
            result=fetch(provider,term)
        except httpx.HTTPStatusError as exc:
            if access.cooldown(provider,exc):
                return {"note":access.pause_note(provider)+"本次不重试。"}
            result={"note":"此库暂时无法访问。"}
        except (httpx.HTTPError,ValueError,TypeError,KeyError,AttributeError,IndexError):
            result={"note":"未能读取此库的记录。"}
        result["time"]=datetime.now(timezone.utc).isoformat(timespec="seconds")
        cache.set(tag,result,3600 if result.get("rows") else 180)
        return result
    finally:
        cache.delete(tag+":busy")


def owner_key(actor,token):
    return f"stli:study:{actor.pk}:{actor.token_version}:{token}"


# Translate a limited vocabulary locally. Never give the public services the editor's question.
ASPECTS = {
    "结构": r"\bstructur\w*", "行动者": r"\b(?:agenc\w*|actors?)\b", "制度变迁": r"institutional change",
    "路径依赖": r"path dependen", "比较": r"\bcompar\w*", "历史": r"\bhistor\w*",
    "机制": r"\bmechanism", "分歧": r"\b(?:disagree|debate|challenge|critici)",
    "阶层": r"\b(?:class|stratification)", "性别": r"\bgender", "权力": r"\bpower",
    "社会网络": r"social network", "治理": r"\bgovernance", "教育": r"\beducation",
    "国家": r"\bstates?\b", "中国": r"\bchin(?:a|ese)\b", "方法": r"\bmethod",
}


def rank(rows,question,terms):
    """Prefer substantive relevance, then diversify. No score is a truth judgment."""
    titles={}
    for p in rows:
        titles.setdefault(p["doi"],set()).add(key(p["title"]))
    aspects=[k+"|"+v for k,v in ASPECTS.items() if k in question]
    words=set(re.findall(r"[a-z]{5,}",question.lower()))-{"openalex","crossref"}
    def score(p):
        full=(p["title"]+" "+p["excerpt"]).lower()
        coverage=sum(bool(re.search(r,full)) for r in aspects)+sum(w in full for w in words)
        return (4*coverage+min(3,len(p["excerpt"])//270)
                +2*int(any(key(p["title"])==key(t) for t in terms))
                +int(bool(re.search("suggest|find|evidence|argue|结果|表明|发现",p["excerpt"],re.I))))
    pool=[]
    seen=set()
    for p in sorted(rows,key=lambda row:(-score(row),row["doi"])):
        ids={"doi:"+p["doi"],"title:"+key(p["title"]),"body:"+key(p["excerpt"])}
        if len(titles[p["doi"]])!=1 or ids.intersection(seen):
            continue
        seen.update(ids)
        pool.append((p,score(p)))
    chosen=[]
    authors=set()
    journals=set()
    covered=set()
    providers=set()
    while pool and len(chosen)<CANDIDATES:
        def quality(item):
            p,value=item
            author=key(p["author"])
            journal={p["issn"],key(p["venue"])}
            fresh=author not in authors and not journals.intersection(journal)
            return (int(fresh),value+10*int(p["topic"] not in covered)+3*int(p["provider"] not in providers))
        best=max(pool,key=quality)
        pool.remove(best)
        p=best[0]
        # First provide independent bylines and journals. Keep other perspectives for the editor.
        chosen.append(p)
        authors.add(key(p["author"]))
        journals.update([p["issn"],key(p["venue"])])
        covered.add(p["topic"])
        providers.add(p["provider"])
    return chosen


def search(actor,query,providers,stamp,*,question="",extra=()):
    terms=list(dict.fromkeys(refs.clean_query("subject",q) for q in [query,*extra]))
    if (not terms or len(terms)>2 or any(not t or BAD.search(t) for t in terms)
            or len(set(providers))!=len(providers)):
        raise ValidationError("请用一个公开的姓名、学术术语或题名检索。")
    trace=[]
    candidates=[]
    for term in terms:
        for provider in providers:
            response=retrieve(actor,provider,term)
            rows=response.get("rows",[])
            trace.append(dict(name=SOURCES[provider][0],term=term,examined=response.get("examined",0),
                         matched=len(rows),time=response.get("time"),cached=response.get("cached",False),
                         note=response.get("note","")))
            candidates.extend(dict(p,topic=term) for p in rows)
    papers=rank(candidates,question,terms)
    token=secrets.token_hex(24)
    snapshot=dict(term=terms[0],terms=terms,providers=providers,trace=trace,papers=papers,stamp=stamp)
    cache.set(owner_key(actor,token),snapshot,1800)
    return token,snapshot


def recommend(papers,question,direction):
    broad=bool(re.search("综述|多些|多找|扩大|尽量多|越多|广泛|全面|更多|多篇|多方|多点",question))
    target=MAX_PAPERS if broad else 10 if direction in ("发展","机制","对读","谱系","比较","反例") else 6
    return [p["id"] for p in papers[:target]]


def citation(p):
    return "依据｜论文摘要 · "+p["author"]+" · "+str(p["year"])+" · "+p["title"]+"｜"+p["excerpt"]


def within_budget(lines):
    return len(lines)<=36 and len(ai.pack({"task":"study","lines":lines}))<=STUDY_BYTES


def load(actor,token,stamp):
    snap=cache.get(owner_key(actor,token))
    if not snap or snap["stamp"]!=stamp:
        raise Changed()
    if any(not enabled(k) for k in snap["providers"] if any(p["provider"]==SOURCES[k][0] for p in snap["papers"])):
        raise PermissionDenied("资料库权限已变，请重新选择。")
    return snap

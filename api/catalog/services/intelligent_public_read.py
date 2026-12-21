"""Resolve only registered scholarly records. Search-engine URLs never become fetch targets."""
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

from lxml import etree, html

import httpx
from django.core.cache import cache

from . import intelligent_access as access

ROOTS = {
    "crossref": "https://api.crossref.org/works",
    "europepmc": "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
    "bioc": "https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/pmcoa.cgi/BioC_json/",
}
# These routes are checked against Crossref's DOI record again after extraction.
PDF = {
    "sociologica.unibo.it": r"/article/download/\d+/\d+",
    "journals.rudn.ru": r"/political-science/article/viewFile/\d+/\d+",
    "ccsenet.org": r"/journal/index\.php/[a-z]{2,10}/article/download/\d+/\d+/\d+/\d+",
    "www.gajrc.com": r"/media/articles/[a-zA-Z0-9_-]+\.pdf",
}
LANDING = {"sociologica.unibo.it": r"/article/view/\d+",
           "journals.rudn.ru": r"/political-science/article/view/\d+"}
LABEL = {"cambridge":"剑桥大学出版社", "crossref": "Crossref", "europepmc": "Europe PMC", "bioc": "PMC 正文"}
ERRORS = (ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError, OverflowError)


def pdf_host(url, registry=PDF):
    if not isinstance(url, str) or len(url) > 256:
        return ""
    for host, path in registry.items():
        if re.fullmatch("https://" + re.escape(host) + path, url):
            return host
    return ""


def cambridge(code,actor):
    """Read only bibliographic metadata. Follow the publisher's fixed article → abstract route."""
    if not re.fullmatch(r"S[0-9X]{16}",code):
        raise ValueError()
    path="/core/product/identifier/"+code+"/type/journal_article"
    started=monotonic()
    with httpx.Client(base_url="https://www.cambridge.org",trust_env=False,follow_redirects=False,
                      headers={"User-Agent":"STL/1.0 (academic metadata; https://books.winstonmo.com)"}) as client:
        for step in range(3):
            remaining=9-(monotonic()-started)
            if remaining<=0 or cache.get(access.pause_key("cambridge")) or not access.permitted(actor,publisher=True):
                return {}
            with client.stream("GET",path,timeout=min(4,remaining)) as resp:
                if re.search("noai|noarchive",resp.headers.get("x-robots-tag",""),re.I):
                    return {}
                if resp.status_code in (301,302):
                    loc=resp.headers.get("location","")
                    if not (step==0 and re.fullmatch(r"/core/journals/[a-z0-9-]+/article/[a-z0-9-]+/[A-F0-9]{32}",loc)
                            or step==1 and loc==path.replace("/article/","/article/abs/")):
                        return {}
                    path=loc
                    continue
                resp.raise_for_status()
                if not step or resp.status_code!=200 or not resp.headers.get("content-type","").startswith("text/html"):
                    return {}
                payload=bytearray()
                for chunk in resp.iter_bytes(chunk_size=32768):
                    payload.extend(chunk)
                    if len(payload)>1_500_000 or monotonic()-started>9:
                        return {}
                return article_info(bytes(payload))
    return {}


def article_info(content):
    page=html.fromstring(content,parser=html.HTMLParser(no_network=True,encoding="utf-8"))
    tags={n.get("name","").lower():n.get("content","") for n in page.xpath("//meta[@name and @content]")}
    if re.search("noai|noarchive",tags.get("robots",""),re.I):
        return {}
    kind=page.xpath('normalize-space(//dt[normalize-space(.)="Type"]/following-sibling::dd[1])')
    if kind not in ("Reviews","Book Reviews","Book Review","Review Article"):
        return {}
    return {"type":kind,**{k:tags.get("citation_"+k,"")[:160] for k in ("doi","author","firstpage","lastpage")}}


def fetch(provider, suffix, params):
    landing = provider in LANDING and pdf_host(suffix,LANDING)==provider
    if landing or (provider in PDF and pdf_host(suffix)==provider):
        url = suffix
    elif provider == "crossref" and (not suffix or re.fullmatch(r"/10\.\d{4,9}/[-._;()/:a-z0-9]{1,140}", suffix)
                                    and ".." not in suffix.split("/")):
        url = ROOTS[provider]+suffix
    elif provider == "bioc" and re.fullmatch(r"PMC\d{1,12}/unicode", suffix):
        url = ROOTS[provider]+suffix
    elif provider == "europepmc" and not suffix:
        url = ROOTS[provider]
    else:
        raise ValueError()
    started = monotonic()
    headers = {"User-Agent": "STL/1.0 (academic metadata; https://books.winstonmo.com)",
               "Accept": "text/html" if landing else ("application/pdf" if provider in PDF else "application/json")}
    with httpx.stream("GET", url, params=params or None, headers=headers, follow_redirects=False,
                      timeout=httpx.Timeout(12 if provider in PDF and not landing else 8, connect=5 if provider=="crossref" else 3), trust_env=False) as resp:
        resp.raise_for_status()
        if (resp.status_code != 200 or "noai" in resp.headers.get("x-robots-tag", "").lower()
                or "noarchive" in resp.headers.get("x-robots-tag", "").lower()):
            raise ValueError()
        content = bytearray()
        for chunk in resp.iter_bytes(chunk_size=32768):
            content += chunk
            if len(content) > 2_500_000 or monotonic()-started > 18:
                raise ValueError()
    if landing:
        tree = html.fromstring(bytes(content),parser=html.HTMLParser(no_network=True,encoding="utf-8"))
        tags = {n.get("name","").lower():n.get("content","") for n in tree.xpath("//meta[@name and @content]")}
        if re.search("noai|noarchive",tags.get("robots",""),re.I):
            return {}
        return {"doi":tags.get("citation_doi"),"license":tags.get("dc.rights",""),
                "texts":[n.get("content","") for n in tree.xpath("//meta[@name='DC.Description']")][:4]}
    if provider not in PDF:
        return json.loads(content)
    if not content.startswith(b"%PDF-"):
        raise ValueError()
    proc = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("intelligent_public_pdf.py"))],
                          input=bytes(content), capture_output=True, timeout=5, env={}, cwd="/", check=True)
    return json.loads(proc.stdout)


def get(provider, actor, notes, *, suffix="", fulltext=False, bibliography=False, **params):
    # Reuse successful public lookups while a different query to this same service is cooling down.
    key = "stli:read:v1:" + hashlib.sha256(json.dumps([provider, suffix, params], sort_keys=True).encode()).hexdigest()
    label = LABEL.get(provider, provider)
    saved = cache.get(key)
    if saved is not None:
        return saved

    def previous():
        if provider in ("crossref","europepmc"):
            earlier = cache.get(key+":last")
            if earlier:
                notes.append(label+" 暂时不可用，沿用 24 小时内查到的公开记录。")
                return earlier
    if cache.get(access.pause_key(provider)):
        notes.append(label+" · "+access.pause_note(provider))
        return previous()
    if not cache.add(key+":busy", 1, 40):
        notes.append(label+" 正在查同一条记录。")
        return
    try:
        if provider!="cambridge" and not access.permitted(actor, fulltext=fulltext and (provider=="bioc" or provider in PDF),
                                bibliography=bibliography and provider=="crossref"):
            notes.append("本分钟的检索次数已用完，已保留查到的资料。")
            return previous()
        try:
            if provider=="cambridge":
                data=cambridge(suffix,actor)
                if data:
                    cache.set(key,data,86400)
                return data
            if provider=="crossref" and bibliography:
                # Stagger uncached bibliography searches, including those by another editor.
                until=monotonic()+2
                while not cache.add("stli:crossref:next",1,1):
                    if monotonic()>=until or cache.get(access.pause_key(provider)):
                        notes.append("Crossref 正在处理其他检索，已保留可用的记录。")
                        return previous()
                    sleep(0.15)
                if cache.get(access.pause_key(provider)):
                    return previous()
            data = fetch(provider, suffix, params)
            # Only metadata responses are cached here. Never cache article bodies or publisher PDFs.
            if provider in ("crossref", "europepmc") and data and len(json.dumps(data).encode()) < 850000:
                count = (data.get("message",{}).get("items") if provider=="crossref"
                         else data.get("resultList",{}).get("result"))
                if isinstance(count,list):
                    cache.set(key, data, (86400 if bibliography else 14400) if count else 300)
                    if count:
                        cache.set(key+":last", data, 86400)
                    else:
                        cache.delete(key+":last")
            return data
        except httpx.HTTPError as exc:
            if access.cooldown(provider, exc):
                notes.append(label+" · "+access.pause_note(provider))
            else:
                notes.append(label+" 暂时无法访问。")
                if isinstance(exc,httpx.HTTPStatusError) and exc.response.status_code<500:
                    cache.delete(key+":last")
                    return
            return previous()
        except (*ERRORS, OSError, subprocess.SubprocessError, etree.Error):
            notes.append(label+" 未返回可核实的材料。")
    finally:
        cache.delete(key+":busy")

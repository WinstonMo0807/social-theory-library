"""Edition-bound chapter locators, review records, and open research citing a specific work."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import re

from catalog.contracts.identifiers import valid_isbn
from . import intelligent_discovery_sources as src, intelligent_follow as follow, intelligent_public_read as net

FIELDS="DOI,title,author,container-title,publisher,published,page,ISSN,ISBN,type,license,link,update-to"


def check_public_record(actor, edition_id, publication_id, *, reason, online=False):
    """Optional editorial lookup. Only an activated public DOI can leave the library."""
    from .knowledge_core import require_editor
    from .discovery_sources import source_queryset

    require_editor(actor)
    if online is not True or reason not in ("publication_update", "conflicting_year"):
        return {"status": "local_only"}

    def current():
        if not follow.policy()[0] or not src.enabled("crossref"):
            return None
        result = source_queryset("edition", ["public"]).filter(
            pk=edition_id, active_catalog_revision_id=publication_id
        ).values_list("active_catalog_revision__snapshot", flat=True).first()
        if not isinstance(result, dict):
            return None
        edition = result.get("edition")
        if not isinstance(edition, dict) or edition.get("id") != str(edition_id):
            return None
        doi = follow.identifier(edition.get("doi"))
        if not doi or any(part in ("", ".", "..") for part in doi.split("/")):
            return None
        return doi, edition.get("publication_year")

    before = current()
    if before is None:
        return {"status": "unavailable"}
    doi, year = before
    notes = []
    result = net.get("crossref", actor, notes, suffix="/"+doi, bibliography=True)
    # Never accept an offline fallback as a fresh update check.
    require_editor(actor)
    if notes or current() != before or not isinstance(result, dict):
        return {"status": "unavailable"}
    record = result.get("message")
    if (result.get("status") != "ok" or not isinstance(record, dict)
            or follow.identifier(record.get("DOI")) != doi):
        return {"status": "unverified"}

    # No article text, search snippets, claims or generated relationships cross this boundary.
    out = dict(status="no_notice_found", purpose="bibliographic_lead", provider="crossref",
               publication=str(publication_id), doi=doi, publication_eligible=False)
    if record.get("updated-by") or record.get("update-to"):
        out["status"] = "check_notice"
    elif reason == "conflicting_year":
        try:
            issued = record["issued"]["date-parts"][0][0]
        except net.ERRORS:
            return {"status": "unverified"}
        if any(type(v) is not int or not 1000 <= v <= 2999 for v in (issued, year)):
            return {"status": "unverified"}
        out.update(status="year_matches" if issued == year else "check_dates", issued=issued)
    return out


def records(actor,notes,**params):
    data=net.get("crossref",actor,notes,bibliography=True,select=FIELDS,**params)
    try:
        items=data["message"]["items"]
        return [r for r in items[:100] if isinstance(r,dict)]
    except net.ERRORS:
        return []


def base(row,kind):
    if row.get("type")!=kind or row.get("update-to"):
        return
    doi=follow.identifier(row.get("DOI"))
    title=follow.clean(row["title"][0],430)
    year=str(row["published"]["date-parts"][0][0])
    if doi and title and re.fullmatch("[12][0-9]{3}",year):
        return dict(doi=doi,url="https://doi.org/"+doi,title=title,year=year)


def journal(row):
    item=base(row,"journal-article")
    author=follow.clean(row["author"][0]["family"],70)
    venue=follow.clean(row["container-title"][0],140)
    if item and author and venue and any(re.fullmatch(r"\d{4}-\d{3}[\dX]",v) for v in row["ISSN"]):
        return dict(item,author=author,venue=venue)


def reviews(rows,title,name):
    hits=[]
    seen=set()
    dois=set()
    for row in rows:
        try:
            item=journal(row)
            if not item or not src.papers.matches(name.split()[-1],item["title"]):
                continue
            text=item["title"]
            if not src.papers.matches(title,text) or item["author"].casefold()==name.split()[-1].casefold():
                continue
            page=row["page"]
            if not re.fullmatch(r"\d{1,5}(?:[-–]\d{1,5})?",page):
                continue
            # The title of a critical essay is not proof of its publication genre.
            explicit=bool(re.search(r"\b(?:book review|review of|recension|reseña)\b|书评",text,re.I))
            signature=(item["author"].casefold(),item["year"],src.papers.key(item["venue"]),re.split("[-–]",page)[0])
            if signature in seen or item["doi"] in dois:
                continue
            seen.add(signature)
            dois.add(item["doi"])
            hits.append(dict(item,page=page,kind="书评" if explicit else "书评或评述线索"))
        except net.ERRORS:
            continue
    return sorted(hits,key=lambda r:(r["kind"]!="书评",r["year"],r["author"]))[:20]


def confirm_reviews(hits,rows,actor,notes):
    candidates={}
    for row in rows:
        try:
            for link in row.get("link",[]):
                match=re.fullmatch(r"https://www\.cambridge\.org/core/services/aop-cambridge-core/content/view/(S[0-9X]{16})",link["URL"])
                if match:
                    candidates[follow.identifier(row["DOI"])]=match[1]
        except net.ERRORS:
            continue
    def check(hit):
        info=net.get("cambridge",actor,notes,suffix=candidates[hit["doi"]])
        page=re.split("[-–]",hit["page"])
        if (info and follow.identifier(info.get("doi"))==hit["doi"]
                and src.papers.key(info.get("author","").split(" ")[-1])==src.papers.key(hit["author"])
                and info.get("firstpage")==page[0] and info.get("lastpage")==page[-1]):
            hit.update(kind="书评" if info["type"]!="Review Article" else "评述文章",confirmed=info["type"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(check,[hit for hit in hits if hit["doi"] in candidates][:4]))
    hits.sort(key=lambda h:(not h.get("confirmed"),h["kind"]!="书评"))


def chapters(books,title,name,isbns,actor,notes):
    for book in books:
        try:
            identity=base(book,"monograph")
            person=book["author"][0]
            author=person["given"]+" "+person["family"]
            publisher=follow.clean(book["publisher"],140)
            if (not identity or not publisher or src.papers.key(identity["title"])!=src.papers.key(title)
                    or src.papers.key(author)!=src.papers.key(name)):
                continue
            numbers=[v for v in book["ISBN"] if v and valid_isbn(v,13)]
            if not isbns.intersection(numbers):
                continue
            isbn=next((s for s in numbers if s in identity["doi"]),next(s for s in numbers if s in isbns))
            break
        except net.ERRORS:
            continue
    else:
        return
    rows=records(actor,notes,filter=f"isbn:{isbn},type:book-chapter",rows=50)
    seen=set()
    found=[]
    for row in rows:
        try:
            item=base(row,"book-chapter")
            if (not item or isbn not in row["ISBN"] or row["publisher"]!=publisher
                    or src.papers.key(row["container-title"][0])!=src.papers.key(title)
                    or item["doi"] in seen or item["doi"]==identity["doi"]):
                continue
            page=row["page"]
            if not re.fullmatch(r"\d{1,5}[-–]\d{1,5}",page) or re.fullmatch(
                    "bibliography|index|references|notes|contents|acknowledgments",item["title"],re.I):
                continue
            start,end=map(int,re.split("[-–]",page))
            if not 0<start<=end:
                continue
            seen.add(item["doi"])
            found.append(dict(item,page=page,start=start))
        except net.ERRORS:
            continue
    if found:
        return dict(identity,author=name,isbn=isbn,publisher=publisher,chapters=sorted(found,key=lambda r:r["start"]))


def citing(row,title,name,year,actor,notes):
    """Require a licensed publisher PDF, a matching bibliography AND a body attribution to that author-year."""
    item=journal(row)
    url=follow.pdf_url(row)
    license_url=follow.open_license(row)
    host=net.pdf_host(url)
    if (not item or not license_url or not year or not host or
            not any(link.get("URL")==url and link.get("intended-application")=="text-mining"
                    and link.get("content-version")=="vor" for link in row.get("link",[]))):
        return
    pages=net.get(host,actor,notes,suffix=url,fulltext=True)
    if (not pages or not re.search(r"(?<!\w)"+re.escape(item["doi"])+r"(?![\w/])",pages[0],re.I)
            or not any(license_url.rstrip("/") in page.lower().replace("http://","https://")
                       and not re.search(r"\bBY[- ](?:NC|SA|ND)\b",page,re.I) for page in (pages[0],pages[-1]))):
        return
    surname=re.escape(name.split()[-1])
    pattern=re.compile(r"\b"+surname+r",?\s+[A-Z]\.?\s*\("+year+r"\)\.?\s+"+re.escape(title)+r"\b",re.I)
    author_year=re.compile(r"\b"+surname+r",?\s+[A-Z]\.?\s*\("+year+r"[a-z]?\)",re.I)
    marker=re.compile(r"\b(?:References|Bibliography|Works Cited)\b")
    boundary=next((i for i,v in enumerate(pages) if marker.search(v)),None)
    if boundary is None:
        return
    references=" ".join(pages[boundary:]).split(marker.search(pages[boundary]).group(),1)[-1]
    if len(author_year.findall(references))!=1 or not pattern.search(references):
        return
    from . import intelligent_deep_read as deep
    cite=re.compile(r"\b"+surname+r"(?:[,; ]+|\s*\()"+year+r"\b",re.I)
    if not any(cite.search(sentence) for _,_,sentences in deep.pdf_index(pages)[0] for sentence in sentences):
        return
    doc=dict(item,source="Crossref",kind=follow.DISCUSSION,pdf=url,license=license_url,
             stamp=sha256("\f".join(pages).encode()).hexdigest(),citation=year)
    deep.prime(doc,{"_document":doc,"license":license_url},pages)
    return doc


def extend(state,actor):
    if state.get("person") or state.get("subject") or not follow.policy()[0] or not src.enabled("crossref"):
        return
    identity=state.get("authority",{})
    title,name=follow.identity(identity)
    if not title or not name:
        return
    notes=state["notes"]
    isbns={v for item in state["facts"] if item["kind"]=="外文版本" for v in item.get("isbns",[])}
    jobs={"reviews":{"query.bibliographic":title+" "+name+" Book Review","filter":"type:journal-article","rows":65}}
    if isbns:
        jobs["books"]={"query.title":title,"query.author":name.split()[-1],"filter":"type:monograph","rows":8}
    if follow.policy()[2] and re.fullmatch(r"[12]\d{3}",str(identity.get("year",""))):
        jobs["open"]={"query.bibliographic":'"'+title+'" '+name,
                      "filter":"has-license:true,has-full-text:true,type:journal-article","rows":100}
    # Crossref public search allows little concurrency. Overlap publisher lookups only.
    rows={"reviews":records(actor,notes,**jobs.pop("reviews"))}
    hits=reviews(rows["reviews"],title,name)
    with ThreadPoolExecutor(max_workers=1) as pool:
        publisher=pool.submit(confirm_reviews,hits,rows["reviews"],actor,notes)
        if "books" in jobs:
            rows["books"]=records(actor,notes,**jobs["books"])
        outline=chapters(rows.get("books",[]),title,name,isbns,actor,notes)
        if "open" in jobs:
            rows["open"]=records(actor,notes,**jobs["open"])
        publisher.result()
    extra=[]
    year=str(identity.get("year",""))
    if re.fullmatch(r"[12]\d{3}",year):
        attempts=0
        # Prefer matches in the paper title, but allow an edition-specific citation in a differently titled paper.
        def topical(row):
            return any(src.papers.matches(word,str(row.get("title",""))) for word in title.split() if len(word)>5)
        for row in sorted(rows.get("open",[]),key=lambda r:not topical(r)):
            try:
                if row.get("DOI","").lower() in state.get("_documents",{}):
                    continue
                if not net.pdf_host(follow.pdf_url(row)) or not follow.open_license(row):
                    continue
                if attempts>=2:
                    break
                attempts+=1
                doc=citing(row,title,name,year,actor,notes)
                if doc:
                    state.setdefault("_documents",{})[doc["doi"]]=doc
                    extra.append(doc["doi"])
                    state.setdefault("readings",[]).append({**{k:doc[k] for k in ("doi","url","year","author","venue","title","kind","source","license")},
                        "ref":"P"+str(len(extra)),"picked":False,"link":doc["pdf"],"pin":"正文和文末书目均提到本书"})
                if len(extra)>=2:
                    break
            except net.ERRORS:
                continue
    state["bibliography"]={"reviews":hits,"book":outline}
    state["steps"].append(dict(label="查书评、原版目录和引文",terms=[title,name]))

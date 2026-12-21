"""Title → verified author → candidate article IDs → a licensed, located passage or a reading link."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
from urllib.parse import quote
import re

from django.conf import settings
from django.core.cache import cache

from . import intelligent_discovery_sources as src, intelligent_public_read as net
from . import intelligent_scholarship as papers

REVIEW, INTERVIEW, ARTICLE, DISCUSSION = "专书书评", "作者访谈", "研究论文", "文内讨论"
KINDS = (REVIEW, INTERVIEW, ARTICLE, DISCUSSION)
COLUMNS = "DOI,title,author,published,abstract,license,container-title,type"


def policy():
    return (getattr(settings, "STL_INTELLIGENT_FOLLOW", True),
            getattr(settings, "STL_INTELLIGENT_PMC", True),
            getattr(settings, "STL_INTELLIGENT_JOURNAL_PDF", True))


def identifier(value):
    if (isinstance(value, str) and len(value) <= 140 and papers.refs.DOI.fullmatch(value)
            and ".." not in value.split("/") and papers.refs.valid_doi(value)):
        return value.lower()
    return ""


def clean(value, limit=250):
    s = papers.text(value)
    if not s or re.search(r"[\[\]{}@]|https?:|www\.", s, re.I):
        return ""
    return src.public.text(s, limit)


def open_license(record):
    for row in record.get("license") or []:
        url = str(row.get("URL", "")).lower().replace("http://", "https://", 1)
        if (papers.LICENSE.fullmatch(url) and row.get("content-version") in ("unspecified", "vor", None)
                and str(row.get("start", {}).get("date-time", ""))[:10] <= date.today().isoformat()):
            return url
    return ""


def card(doi, title, author, venue, year, kind, **extra):
    if not (doi and title and author and venue and str(year).isdigit() and 1500 <= int(year) <= date.today().year):
        return
    return dict(doi=doi, title=title, author=author, venue=venue, year=str(year), kind=kind,
                url="https://doi.org/"+doi, **extra)


def journal(row, original, person):
    if row["type"] != "journal-article" or row.get("update-to"):
        return
    doi, title = identifier(row["DOI"]), clean(row["title"][0])
    surname = person.split()[-1]
    words = {s.lower().rstrip("s") for s in original.split() if len(s) >= 5}
    hit = papers.matches(original, title)
    on_author = papers.matches(person, title)
    if not (hit or on_author):
        return
    if re.search(r"\b(?:book review|review of|recension|reseña)\b|书评", title, re.I):
        if not hit or not papers.matches(surname, title):
            return
        kind = REVIEW
    elif on_author and re.search(r"\b(?:conversation|interview|entretien)\b|访谈", title, re.I):
        kind = INTERVIEW
    elif hit or (on_author and words.intersection(s.rstrip("s") for s in re.findall("[a-z]{4,}", title.lower()))):
        kind = ARTICLE
    else:
        return
    authors = row["author"]
    author = clean(authors[0].get("family") or authors[0].get("name"), 70)
    return card(doi, title, author, clean(row["container-title"][0], 140), row["published"]["date-parts"][0][0],
                kind, source="Crossref", license=open_license(row), direct=hit)


def europe(row):
    pmc = row.get("pmcid", "")
    if (not re.fullmatch(r"PMC\d{1,12}", pmc) or row.get("isOpenAccess") != "Y" or
            row.get("license", "").lower() not in ("cc by", "cc0") or row.get("isRetracted") == "Y"):
        return
    return card(identifier(row.get("doi")), clean(row["title"]).rstrip("."),
                clean(row["authorString"].split(",")[0], 70), clean(row["journalInfo"]["journal"]["title"], 140),
                row["pubYear"], DISCUSSION, pmc=pmc, source="Europe PMC", license=row["license"])


def identity(ident):
    title = next((s for s in ident.get("names", []) if re.search("[A-Za-z]", s) and src.term(s)), "")
    name = next((s for s in ident.get("people", []) if re.search("[A-Za-z]", s) and len(s.split()) >= 2 and src.term(s)), "")
    return title, name


def candidates(ident, actor, notes):
    title, name = identity(ident)
    active, pmc, _ = policy()
    if not active or not title or not name:
        return []
    words = [s for s in title.split() if len(s)>3][-2:]
    services = []
    if src.enabled("crossref"):
        query = name+" theory "+" ".join(words)
        services.append(("crossref", {"query.bibliographic":query, "filter":"has-abstract:true,type:journal-article",
                                       "rows":55, "select":COLUMNS}))
    if pmc:
        services.append(("europepmc", {"query":'"'+title+'" AND OPEN_ACCESS:Y', "format":"json",
                                       "resultType":"core", "pageSize":5}))
    def lookup(job):
        provider, params = job
        data = net.get(provider, actor, notes, **params) or {}
        try:
            rows = data["message"]["items"] if provider == "crossref" else data["resultList"]["result"]
            for row in rows[:55]:
                try:
                    result = journal(row, title, name) if provider == "crossref" else europe(row)
                    if result:
                        yield result
                except net.ERRORS:
                    continue
        except net.ERRORS:
            return
    groups = {kind:[] for kind in KINDS}
    seen = set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        for group in pool.map(lambda job:list(lookup(job)), services):
            for row in group:
                if row["doi"] not in seen:
                    seen.add(row["doi"])
                    groups[row["kind"]].append(row)
    # Do not let ten catalog hits or reviews displace a primary interview or article.
    for group in groups.values():
        group.sort(key=lambda r:(not r["license"], not r.get("direct")))
    rows = [g[i] for i in range(3) for g in groups.values() if i < len(g)][:7]
    return [{**row, "ref":"C"+str(i+1)} for i,row in enumerate(rows)]


def seeds(choices):
    for row in choices:
        label = row["title"] if len(row["title"]) <= 135 else row["title"][:131]+"…"
        yield dict(kind="候选"+row["ref"]+" "+row["kind"], source=row["source"],
                   title=f"{row['author']} ({row['year']}) {label}")


def chosen(choices, plan):
    by_id = {r["ref"]:r for r in choices}
    selected = [by_id[k] for k in plan.get("follow", []) if k in by_id][:4]
    ordered = list(selected)
    for row in choices:
        if not any(other["kind"]==row["kind"] for other in ordered) or (
                row["license"] and not any(other["kind"]==row["kind"] and other["license"] for other in ordered)):
            ordered.append(row)
    # Preserve coverage across types, then use spare slots for open body matches.
    for row in choices:
        if row.get("pmc") and row.get("license") and row not in ordered:
            ordered.append(row)
    return [{**r, "picked":r in selected} for r in ordered[:6]]


def sentences(text):
    body = " ".join(re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "", text).split())
    for sentence in re.split(r"(?<!\b[A-Z]\.)(?<=[.!?])\s+(?=[A-Z“‘])|(?<=\.”)\s+(?=[A-Z])|;\s+(?=[A-Z][a-z]+ [A-Z]\.)", body):
        if (42 <= len(sentence) <= 223 and sentence.endswith((".", "!", "?", ".”", "”."))
                and not re.search(r"(?i)\b(?:references|bibliography|keywords|copyright|doi)\b|©", sentence)):
            safe = clean(sentence)
            if safe:
                yield safe


def pdf_url(record):
    links = [row.get("URL") for row in record.get("link", []) if row.get("content-type")=="application/pdf"]
    links.append(record.get("resource", {}).get("primary", {}).get("URL"))
    for link in links:
        if isinstance(link, str):
            url = re.sub("^http://", "https://", link)
            if net.pdf_host(url):
                return url
    return ""


def pdf_pin(row, record, title, name, actor, notes):
    url = pdf_url(record)
    if not url or not policy()[2]:
        return
    pages = net.get(net.pdf_host(url), actor, notes, suffix=url)
    if not pages or not re.search(r"(?<!\w)"+re.escape(row["doi"])+r"(?![\w/])", pages[0], re.I):
        return
    author = name.split()[-1]
    # Explicit BY is checked in the article itself, including records whose Crossref version is unspecified.
    license_url = open_license(record)
    licensed = bool(license_url and license_url.rstrip("/") in pages[0].lower().replace("http://","https://")
                    and not re.search(r"\bBY[- ](?:NC|ND|SA)\b", pages[0], re.I))
    if row["kind"] == REVIEW:
        if not (papers.matches(title, pages[0]) and papers.matches(author, pages[0]) and
                any(papers.matches(author, part) and not papers.matches(title, part)
                    for part in sentences(pages[0]))):
            return
        if not licensed:
            # Record a page locator only, not a copyrighted sentence or a cloud input.
            tag = "CC BY-NC 4.0" if "CC BY-NC 4.0" in pages[0] else "未确认摘录许可"
            return dict(pin="书评正文 · PDF 第 1 页", link=url+"#page=1", license=tag, excerpt="")
    if not licensed:
        return
    if row["kind"]==INTERVIEW and not any(papers.matches(author, r.get("family","")) for r in record["author"]):
        return
    options = []
    abstract = papers.text(record.get("abstract"))
    for i, page in enumerate(pages):
        for part in sentences(page):
            direct = papers.matches(title, part)
            if row["kind"]==INTERVIEW and (not direct or not re.search(r"\b(?:I|we|my|our)\b", part)):
                continue
            if not direct and not papers.matches(author, part):
                continue
            if re.search(r"\b(?:ISBN|University Press|Vol\.|pp\.|ed\.)", part):
                continue
            in_abstract = papers.key(part) in papers.key(abstract)
            if not in_abstract and not direct and row["kind"]==ARTICLE:
                continue
            score = 5*direct + 2*int(bool(re.search(r"compar|argu|suggest|critic|contrast", part, re.I)))
            score += int(bool(re.search(r"argu|critic|contrast",part,re.I)))
            label = "作者访谈" if row["kind"]==INTERVIEW else ("论文摘要" if in_abstract else "论文正文")
            options.append((score, dict(pin=f"{label} · PDF 第 {i+1} 页", link=url+f"#page={i+1}",
                                         license=license_url, excerpt=part)))
    hit=best(options)
    if hit:
        hit["_document"]=dict(pdf=url,stamp=sha256("\f".join(pages).encode()).hexdigest(),
                              language="俄语" if sum(len(re.findall("[а-я]",p)) for p in pages)>600 else "")
        from . import intelligent_deep_read as deep
        deep.prime(row,hit,pages)
    return hit


def best(options):
    if not options:
        return
    ranked = sorted(options, key=lambda v:v[0], reverse=True)
    first = ranked[0][1]
    for _, item in ranked[1:]:
        if (item["excerpt"]!=first["excerpt"] and
                re.search(r"argu|critic|compar|suggest|contrast|notes that", item["excerpt"], re.I)):
            first["additional"] = item
            break
    return first


def article_link(pmc, sent):
    # Public text-fragment links degrade to the full article on older readers.
    start=" ".join(sent.split()[:10])
    return "https://pmc.ncbi.nlm.nih.gov/articles/"+pmc+"/#:~:text="+quote(start,safe="")


def nearby(paragraph, sentence):
    if sentence not in paragraph:
        return []
    # Never bridge sections. Keep nearby complete statements and their qualifications.
    after=paragraph.split(sentence,1)[1]
    return [s for s in sentences(after) if s in after][:4]


def follow_question(question, rows, context):
    """Match an explicit research question to further statements in the same licensed paragraph."""
    if not question or len(question)>170 or "\n" in question or "\r" in question or not question.endswith(("？","?")) or not src.public.text(question):
        return []
    terms = set()
    for zh, en in papers.ASPECTS.items():
        if zh in question:
            terms.add(en)
    for zh, en in (("批评",r"\bcritic"),("比较",r"\bcompar"),("控制",r"\bcontrol"),
                   ("方法",r"\bmethod"),("因果",r"\bcaus"),("解释",r"\bexpla"),("争议",r"\bdebat"),
                   ("阶级",r"\bclass"),("结构",r"\bstructur"),("革命",r"\brevolut")):
        if zh in question and not any(t.startswith(en) or en.startswith(t) for t in terms):
            terms.add(en)
    cited={int(n) for n in re.findall(r"\[(\d{1,3})\]",question)}
    if len(cited)>1 or (len(terms)<2 and not cited):
        return []
    for i,row in enumerate(rows,1):
        if cited and i not in cited:
            continue
        if row.get("kind")!="论文正文" or not row.get("doi"):
            continue
        group=context.get(row["doi"])
        if not group or group["pin"]!=row.get("pin") or group["excerpt"]!=row.get("title"):
            continue
        relevant=[t for t in terms if re.search(t,row["title"],re.I)]
        if len(relevant)<2 and i not in cited:
            continue
        choices=[]
        for sent in group["next"]:
            if (not clean(sent,223) or any(s["title"]==sent for s in rows)
                    or any(c["title"]==sent for c in choices)
                    or (i in cited and relevant and not any(re.search(t,sent,re.I) for t in terms))
                    or (i not in cited and sum(bool(re.search(t,sent,re.I)) for t in relevant)<2)):
                continue
            choices.append(dict(index=i, title=sent, link=article_link(group["pmc"],sent), pin=row["pin"]))
        if choices:
            if cited:
                # Prefer topical sentences but preserve the relative order of the two selected passages.
                best=sorted(range(len(choices)),key=lambda k:sum(bool(re.search(t,choices[k]["title"],re.I)) for t in terms),reverse=True)[:2]
                return [choices[k] for k in sorted(best)]
            return choices[:2]
    return []


def pmc_pin(row, title, name, actor, notes):
    doc = net.get("bioc", actor, notes, suffix=row["pmc"]+"/unicode")
    if not doc:
        return
    parts=verified_passages(row,doc)
    if not parts:
        return
    hits = []
    for part in parts:
        info = part["infons"]
        if (info.get("type")!="paragraph" or info["section_type"] in ("REF","BACK","TABLE","FIG","APPENDIX")
                or not papers.matches(title,part["text"])):
            continue
        for sent in sentences(part["text"]):
            if papers.matches(title, sent) and len(sent.split())>=10:
                rank = int(bool(re.search(r"critic|debate|method|argu|compar|caus", sent, re.I)))
                hits.append((rank, dict(pin=f"论文正文 · BioC 段落起点 {int(part['offset'])}",
                        link=article_link(row["pmc"],sent), next=nearby(part["text"],sent),
                        license=row["license"], excerpt=sent)))
    hit=best(hits)
    if hit:
        hit["_document"]=dict(pmc=row["pmc"],stamp=passage_stamp(parts))
        from . import intelligent_deep_read as deep
        deep.prime(row,hit,parts)
    return hit


def passage_stamp(parts):
    return sha256(repr([(p.get("offset"),p.get("text"),p.get("infons",{}).get("type")) for p in parts]).encode()).hexdigest()


def verified_passages(row,doc):
    article = doc[0]["documents"][0]
    head = article["passages"][0]
    meta = head["infons"]
    if (article["id"]!=row["pmc"] or meta["article-id_pmc"]!=row["pmc"]
            or identifier(meta["article-id_doi"])!=row["doi"] or papers.key(head["text"])!=papers.key(row["title"])
            or not re.search(r"Creative Commons Attribution [234]\.0 International License", meta["license"])):
        return
    return article["passages"]


def batch_records(ids, actor, notes):
    ids = list(dict.fromkeys(doi for doi in ids if identifier(doi) and "," not in doi))[:12]
    if not ids:
        return {}
    data = net.get("crossref", actor, notes, filter=",".join("doi:"+d for d in sorted(ids)), rows=len(ids))
    try:
        rows = data["message"]["items"]
        results = {}
        for row in rows[:12]:
            doi = identifier(row.get("DOI"))
            if doi in ids:
                results[doi] = row if doi not in results else None
        return {k:v for k,v in results.items() if v}
    except net.ERRORS:
        return {}


def detail(row, title, name, records):
    record = records.get(row["doi"])
    if not record:
        return
    check = journal(record, title, name)
    if (not check or any(check[k]!=row[k] for k in ("doi","kind","title","author","year","venue","license"))
            or not any(re.fullmatch(r"\d{4}-\d{3}[\dX]",s) for s in record["ISSN"])):
        return
    return record


def trail(rows, title, name, actor, notes, checked=None):
    """One additional bibliography hop only, retaining the citing source for each hit."""
    pending = {}
    for row, record in rows:
        if not record or not row["picked"]:
            continue
        refs = record.get("reference")
        if not isinstance(refs, list):
            continue
        ids = [identifier(r.get("DOI")) for r in refs[:100] if isinstance(r, dict)]
        for doi in sorted(ids, key=lambda d:not d.startswith(row["doi"].split("/")[0]+"/")):
            if doi and not any(doi==item["doi"] for item,_ in rows):
                pending.setdefault(doi,row["ref"])
    hits = []
    for doi, record in batch_records(list(pending), actor, notes).items():
        try:
            if record.get("type")!="journal-article" or record.get("update-to"):
                continue
            label = clean(record["title"][0])
            author = clean(record["author"][0]["family"],70)
            abstract = papers.text(record.get("abstract"))
            exact = papers.matches(title,label) or papers.matches(title,abstract)
            related = papers.matches(name,label) and any(w.lower().rstrip("s") in label.lower()
                                                       for w in title.split() if len(w)>=6)
            if not label or not author or not (exact or related):
                continue
            if checked is not None:
                checked[doi]=record
            hits.append(dict(source="Crossref", kind="由 "+pending[doi]+" 的参考文献查到", title=label,
                             url="https://doi.org/"+doi, author=author, via=pending[doi], doi=doi))
        except net.ERRORS:
            continue
    return hits[:6]


def summary_pin(row, record, title, name, actor, notes):
    license_url = open_license(record)
    if not license_url:
        return
    link = row["url"]
    confirmed = any(r.get("content-version")=="vor" and r.get("URL")==license_url for r in record.get("license", []))
    body = papers.text(record.get("abstract"))
    if not confirmed:
        link = re.sub("^http://","https://",record.get("resource",{}).get("primary",{}).get("URL",""))
        host = net.pdf_host(link,net.LANDING)
        if not host or not policy()[2]:
            return
        page = net.get(host,actor,notes,suffix=link)
        if (not page or identifier(page["doi"])!=row["doi"]
                or page["license"].lower().replace("http://","https://").rstrip("/")!=license_url.rstrip("/")
                or not any(papers.key(papers.text(v))==papers.key(body) for v in page["texts"])):
            return
    options = []
    for sent in sentences(body):
        if papers.matches(name.split()[-1],sent) or papers.matches(title,sent):
            score = int(bool(re.search(r"critic|suggest|argu|contrast",sent,re.I)))
            options.append((score,dict(pin="刊方摘要",link=link,license=license_url,excerpt=sent)))
    return best(options)


def read(row, title, name, record, actor, notes):
    if not row.get("pmc") and not record:
        return
    stamp = repr((row["doi"], title, name, row["title"], row["license"], row.get("pmc"), policy(),
                  pdf_url(record) if record else ""))
    key = "stli:reading:3:" + sha256(stamp.encode()).hexdigest()
    saved = cache.get(key)
    if saved is not None:
        return saved
    if row.get("pmc"):
        hit = pmc_pin(row, title, name, actor, notes)
    else:
        hit = pdf_pin(row, record, title, name, actor, notes)
        if not hit:
            hit = summary_pin(row, record, title, name, actor, notes)
    if hit:
        # Only the checked pin and permitted short excerpt, never an entire paper.
        cache.set(key,hit,86400 if "摘要" not in hit["pin"] else 1800)
    return hit


def lead_ids(leads):
    # Extract only an identifier from previously discovered links. Never open a search-result URL.
    ids=[]
    for row in leads:
        link=row.get("url","")
        candidate=identifier(row.get("doi"))
        if not candidate and link.startswith("https://doi.org/"):
            candidate=identifier(link.removeprefix("https://doi.org/"))
        if candidate and candidate not in ids:
            ids.append(candidate)
    return ids


def supplement(records, rows, title, name, prefix, limit):
    # Same independent metadata checks for a DOI discovered by search or a bibliography hop.
    extra=[]
    for doi, record in records.items():
        if any(r["doi"]==doi for r,_ in rows):
            continue
        try:
            row=journal(record,title,name)
            if not row or not (row["license"] or row["kind"]==REVIEW) or not detail(row,title,name,records):
                continue
            extra.append(({**row,"picked":False,"ref":prefix+str(len(extra)+1)},record))
            if len(extra)>=limit:
                break
        except net.ERRORS:
            continue
    rows.extend(extra)


def enrich(state, actor):
    candidates = state.pop("candidates", [])
    selected = chosen(candidates, state["plan"])
    title, name = identity(state.get("authority",{}))
    if not (policy()[0] and title and name):
        return
    notes = state["notes"]
    ids = [r["doi"] for r in selected if not r.get("pmc")]
    if src.enabled("crossref"):
        ids.extend(lead_ids(state["leads"]))
    else:
        ids=[]
    if not selected and not ids:
        return
    records = batch_records(ids,actor,notes)
    rows = []
    for row in selected:
        try:
            record = None if row.get("pmc") else detail(row, title, name, records)
        except net.ERRORS:
            record = None
        rows.append((row, record))

    supplement(records,rows,title,name,"D",2)
    if not rows:
        return
    references={}
    deeper = trail(rows,title,name,actor,notes,references)
    supplement(references,rows,title,name,"R",1)

    def resolve(pair):
        row, record = pair
        try:
            return read(row, title, name, record, actor, notes)
        except net.ERRORS:
            return None

    state["readings"] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        lookups = list(pool.map(resolve, rows))
        for (row,record), hit in zip(rows,lookups):
            item = {k:row[k] for k in ("ref","title","kind","author","year","venue","doi","url","source","picked")}
            if hit:
                item.update({k:v for k,v in hit.items() if k not in ("additional","next","_document")})
                if hit.get("_document"):
                    state.setdefault("_documents",{})[row["doi"]]={**item,**hit["_document"]}
                if hit.get("next") and row.get("pmc"):
                    state.setdefault("_paragraphs",{})[row["doi"]]=dict(
                        next=hit["next"],pmc=row["pmc"],pin=hit["pin"],excerpt=hit["excerpt"])
            state["readings"].append(item)
            if not hit or not hit["excerpt"]:
                continue
            label = hit["pin"].split(" · ")[0]
            if label in ("论文摘要","刊方摘要"):
                label = "开放论文摘要"
            state["facts"].append(dict(kind=label, title=hit["excerpt"], source=row["source"], url=row["url"],
                author=row["author"], year=row["year"], publication=row["title"], venue=row["venue"],
                license=hit["license"], link=hit["link"], pin=hit["pin"], doi=row["doi"]))
            if hit.get("additional"):
                state["facts"][-1]["additional"] = {k:v for k,v in hit["additional"].items() if k!="next"}
    found={r["doi"] for r,_ in rows}
    state["leads"]=[r for r in state["leads"]+deeper+candidates if r.get("doi") not in found]
    links = [r["ref"]+" "+r["author"] for r,_ in rows]
    state["steps"].append(dict(label="沿线索查正文", terms=links))
    if deeper:
        state["steps"].append(dict(label="沿参考文献再查一轮", terms=[r["via"]+" → "+r["author"] for r in deeper]))

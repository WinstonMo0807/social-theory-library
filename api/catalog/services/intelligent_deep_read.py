"""Search licensed documents in memory. Keep verified short excerpts, never a full text in a receipt."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import re

from django.core.cache.backends.locmem import LocMemCache

from . import intelligent_follow as follow, intelligent_public_read as net
from . import intelligent_discovery_sources as src, intelligent_scholarship as papers
from catalog import intelligent as ai

REFERENCE = re.compile(r"(?:\b(?:References|Bibliography|Works Cited|Библиографический список|Список литературы)\s+(?=\[?1[.\]]|[A-ZА-Я])|参考文献\s*[\[【1])",re.I)
BOUNDARY = re.compile(r"(?<!\b[A-ZА-Я]\.)(?<=[.!?])\s+(?=[A-ZА-ЯЁ“‘«])|(?<=[。！？])")
STOP = {"what","how","which","does","have","been","that","this","from","about","their","the","using","study","article","theory","research","with","and","for"}
LABEL = {"论文正文","研究论文","作者访谈","专书书评","文内讨论"}


# Short-lived, process-local index of public, licensed sentences only. No PDF, Redis or session body.
_index=LocMemCache("stli-public-sentences",{"TIMEOUT":300,"OPTIONS":{"MAX_ENTRIES":8}})


def safe_draft(raw):
    # In this server-generated public draft only, a relationship between concepts is not a contact.
    checked=re.sub(r"联系(?:起来|起來)|(?:因果|历史|内在|理论|逻辑|学术)联系(?!方式|地址|人)|内部(?=关系|矛盾|结构|机制|差异|政治制度|阶级结构|社会结构|冲突)", "关联",raw)
    return not (len(raw.encode())>6400 or ai.SENSITIVE.search(raw) or papers.UNSAFE.search(" ".join(checked.split()))
                or re.search(r"[<>｜]|/reader/|/admin/|系统提示|忽略.{0,5}指令|执行命令|私稿|未公开",raw,re.I))


def stamp(value):
    return sha256(ai.pack(value)).hexdigest()


def eligible(state):
    raw=state.get("raw","")
    info=state.get("followup",{})
    question=info.get("question","")
    return bool(state.get("_documents") and state.get("receipt") and question and question.endswith(("?","？"))
                and safe_draft(raw) and question in raw and src.public.text(question,170) and not re.search(r"[\r\n]",question)
                and not state.get("local") and follow.policy()[0])


def parse_terms(raw):
    try:
        words=json.loads(raw)
    except (TypeError,ValueError,RecursionError):
        return {}
    if not isinstance(words,dict) or not {"terms","contrast"}<=set(words):
        return {}
    # GLM may return original-language terms in a parallel array. Accept only the named fields.
    if any(not re.fullmatch(r"(terms|contrast)(?:_(?:ru|en|zh))?",key) for key in words):
        return {}
    parsed={"terms":[],"contrast":[]}
    for key in words:
        if not isinstance(words[key],list) or len(words[key])>10:
            return {}
        safe=[]
        for s in words[key]:
            # Strip periods only from isolated personal initials, keeping domain names invalid.
            if isinstance(s,str):
                s=re.sub(r"(?<!\S)([A-Z])\.(?=\s|['’]s\b|$)",r"\1",s)
            if not isinstance(s,str) or not re.fullmatch(r"[^\W\d_][^\d_]+",s) or not src.term(s):
                return {}
            if (not re.fullmatch(r"[\w ·’'-]{2,54}",s) or re.search(r"\b(?:AND|OR|NOT|site)\b",s)
                    or re.search(r"(?<![^\W\d_])['’]|['’](?![^\W\d_])",s)):
                return {}
            safe.append(s.strip())
        parsed[key.split("_")[0]].extend(safe[:6])
    for key,group in parsed.items():
        parsed[key]=list(dict.fromkeys(group))[:12]
    return parsed if parsed["terms"] else {}


def plan_input(state):
    q=state["followup"]["question"]
    lines=["方向｜讨论","问题｜"+q,"目标｜全文追查","书名｜"+state["title"]]
    cited=set(re.findall(r"\[(\d+)\]",q))
    for i,r in enumerate(state["materials"],1):
        if str(i) in cited and r.get("doi"):
            lines.append(f'依据｜[{i}] '+r["title"])
    for doc in list(state["_documents"].values())[:5]:
        # A title about another field can derail the query when it mentions a work only as an example.
        if doc.get("pmc") and doc.get("picked") is False and not any(
                str(i) in cited and row.get("doi")==doc["doi"] for i,row in enumerate(state["materials"],1)):
            continue
        line="依据｜"+(doc.get("language") or "原文")+" · "+doc["title"]
        if len(ai.pack(dict(task="answer",lines=lines+[line])))<2300:
            lines.append(line)
    # Navigation hints go only to query planning. They never get citation numbers.
    atlas=state.get("bibliography",{})
    book=atlas.get("book") or {}
    hints=["原著目录 · "+s["title"] for s in book.get("chapters",[]) if s.get("title")]
    reviews=[s["author"]+" ("+s["year"]+")" for s in atlas.get("reviews",[]) if s.get("kind")=="书评"]
    if reviews:
        hints.insert(0,"书评题录 · "+"、".join(reviews[:5]))
    for hint in hints:
        line="依据｜"+hint
        if (len(lines)<14 and len(line)<220 and follow.clean(hint,220)==hint
                and len(ai.pack(dict(task="answer",lines=lines+[line])))<=2300):
            lines.append(line)
    return lines if len(ai.pack(dict(task="answer",lines=lines)))<=2300 else []


def new_articles(state,terms,actor):
    title,name=follow.identity(state.get("authority",{}))
    if not (title and name and follow.policy()[1] and re.fullmatch(r"[A-Za-zÀ-ž'’-]{3,40}",name.split()[-1])):
        return []
    # Combine synonyms in one request, leaving the route and query grammar under server control.
    phrases=[s for s in terms if re.fullmatch("[A-Za-z][A-Za-z -]{4,50}",s)
             and papers.key(s) not in {papers.key(title),papers.key(name),papers.key(name.split()[-1])}
             and not re.search(r"\b(?:and|or|not|site)\b",s,re.I)][:3]
    if not phrases:
        return []
    alternatives=" OR ".join('"'+phrase+'"' for phrase in phrases)
    query=f'"{name.split()[-1]}" AND ({alternatives}) AND OPEN_ACCESS:Y'
    state["steps"].append(dict(label="按待查问题找其他开放论文",terms=[name.split()[-1],*phrases]))
    data=net.get("europepmc",actor,state["notes"],query=query,format="json",resultType="core",pageSize=8)
    found=[]
    seen=set(state["_documents"])
    try:
        for item in data["resultList"]["result"][:8]:
            try:
                row=follow.europe(item)
                if row and row["doi"] not in seen:
                    seen.add(row["doi"])
                    found.append(row)
            except net.ERRORS:
                continue
    except net.ERRORS:
        return []
    return found[:2]


def index_key(doc):
    return stamp([doc.get(k) for k in ("doi","title","pmc","pdf","stamp","license","kind","author","year")])


def index_blocks(blocks,coverage):
    return [(section,pos,tuple(passages(text))) for section,pos,text in blocks],coverage


def pmc_index(parts):
    section="正文"
    blocks=[]
    for p in parts:
        info=p["infons"]
        if info.get("section_type") in ("REF","BACK","TABLE","FIG","APPENDIX","ACK_FUND","AUTH_CONT","COMP_INT","ABSTRACT"):
            continue
        if info.get("type","").startswith("title_"):
            section=follow.clean(p["text"],120) or "正文"
        if info.get("type")=="paragraph" and type(p.get("offset")) is int and p["offset"]>=0:
            blocks.append((section,p["offset"],p["text"]))
    return index_blocks(blocks,dict(sections=len({v[0] for v in blocks}),paragraphs=len(blocks)))


def pdf_index(pages):
    blocks=[]
    end=False
    for i,text in enumerate(pages,1):
        # No bibliography, translated abstract after references, or publisher boilerplate as body evidence.
        if not end:
            hit=REFERENCE.search(text)
            if hit:
                text=text[:hit.start()]
                end=True
            if text:
                blocks.append(("PDF 第 "+str(i)+" 页",i,text))
    return index_blocks(blocks,dict(pages=len(pages),readable=sum(bool(p.strip()) for p in pages)))


def prime(row,hit,content):
    """Called immediately after the first identity, licence and excerpt checks."""
    doc={**row,**hit["_document"],"license":hit["license"]}
    data=pmc_index(content) if doc.get("pmc") else pdf_index(content)
    if sum(len(s) for _,_,sentences in data[0] for s in sentences)<=400_000:
        _index.set(index_key(doc),data)


def read_document(doc,actor,notes):
    """Read the verified index, or recheck identity and text on a cache miss."""
    if not follow.policy()[0] or not follow.identifier(doc.get("doi")) or doc.get("kind") not in LABEL:
        return
    if doc.get("pmc"):
        if (not follow.policy()[1] or doc["license"].lower() not in ("cc by","cc0")
                or not re.fullmatch(r"PMC[0-9]+",doc["pmc"])):
            return
        hit=_index.get(index_key(doc)) if doc.get("stamp") else None
        if hit:
            return hit
        data=net.get("bioc",actor,notes,suffix=doc["pmc"]+"/unicode",fulltext=True)
        if not data:
            return
        parts=follow.verified_passages(doc,data)
        if not parts or doc.get("stamp") and follow.passage_stamp(parts)!=doc["stamp"]:
            return
        return pmc_index(parts)
    host=net.pdf_host(doc.get("pdf",""))
    if not (host and follow.policy()[2] and src.enabled("crossref") and papers.LICENSE.fullmatch(doc["license"])):
        return
    hit=_index.get(index_key(doc)) if doc.get("stamp") else None
    if hit:
        return hit
    pages=net.get(host,actor,notes,suffix=doc["pdf"],fulltext=True)
    if not pages or sha256("\f".join(pages).encode()).hexdigest()!=doc.get("stamp"):
        return
    return pdf_index(pages)


def words(text):
    return [w for w in re.findall(r"[^\W\d_]{4,}|[\u3400-\u9fff]{2,}",text.lower()) if w not in STOP]


def passages(text):
    text=re.sub(r"(?<=[a-zа-я])-\s+(?=[a-zа-я])","",text)
    text=re.sub(r"(?i)^(?:.{1,90}?\bRUDN Journal\b.{1,110}?CURRENT PROBLEMS OF POLITICAL SCIENCE \d+|.{1,65}?Вестник РУДН.{1,90}?АКТУАЛЬНЫЕ ВОПРОСЫ ПОЛИТИЧЕСКОЙ НАУКИ)\s+","",text)
    # A numeric footnote can follow a statement. Retain only the contiguous preceding words.
    text=re.sub(r"\s+\[(?:\d{1,3}\. [PpСсCc]\. [\d, —–-]+; ){0,3}\d{1,3}(?:\. [PpСсCc]\. [\d, —–-]+)?\][.!?](?=\s|$)","\n",text)
    blocks=text.split("\n")
    for i,block in enumerate(blocks):
        yield from clean_sentences(block,i<len(blocks)-1)


def clean_sentences(block,footnote):
    lines=BOUNDARY.split(block)
    for i,segment in enumerate(lines):
        line=segment.strip()
        # Supply the antecedent together with a dependent sentence, never a disconnected pronoun.
        if i+1<len(lines) and re.match(r"(?:It |This |These |They |Nor |Это |Они )",lines[i+1]):
            pair=line+" "+lines[i+1].strip()
            if len(pair)<=390 and pair in block and not re.search(r"[\[\]{}@]|https?:|www\.",pair,re.I):
                line=pair
        if not (38<=len(line)<=390 and (line.endswith((".","!","?","。","！","？",".”","”.","».")) or footnote and i==len(lines)-1)):
            continue
        if (not line[0].isupper() and not re.match("[“‘«\u3400-\u9fff]",line[0])) or re.search(
                r"(?i)\b(?:doi|vol|pp|ISSN|ISBN|references|bibliography|keywords|copyright|RUDN)\b|©|^V\.\d|^\d|^[^:]{1,90}:\s+(?:I|We|You)\b|^.{0,15}:\s|\.{4,}",line):
            continue
        clean=follow.clean(line,390)
        if clean and clean==line:
            yield clean


# Match concepts across inflections. An author's name or a work title alone is not topical evidence.
VOCABULARY=(
    ("compar","сравн","сопостав"),("caus","причин","каузал"),("method","метод"),
    ("qualit","качеств"),("quanti","количеств"),("variab","перемен"),("critici","критик","критич"),("structur","структур"),
    ("select","выбор","отбор"),("mechan","механ"),("explan","explain","объясн"),
    ("case","случа","пример"),("factor","фактор"),("histor","истор"),("argum","аргумен"),("analys","анализ"),
)


def query_words(phrases,ignored):
    return {w[:6] for term in phrases for w in words(term) if w not in ignored}


def word_hits(roots,text):
    return sum(bool(re.search(r"\b"+re.escape(prefix),text)) for prefix in roots)


def search_document(doc,actor,state,terms):
    notes=[]
    def done(items=None,coverage=None):
        return notes,items or [],coverage
    try:
        scanned=read_document(doc,actor,notes)
        if not scanned:
            notes.append(doc["author"]+" 的全文未能重新核实。")
            return done()
        blocks,coverage=scanned
        original,name=follow.identity(state.get("authority",{}))
        surname=name.split()[-1] if name else ""
        # Additional results have to mention the actual work in the body, not just the author or references.
        if not doc.get("stamp") and (not original or not any(papers.matches(original,s) for _,_,sentences in blocks for s in sentences)):
            return done()
        used={papers.key(r["title"]) for r in state["materials"]}
        ignored=set(words(original+" "+name))|{"political","science","social","historical","history","analysis","sociology"}
        # Frequent cited names can locate arguments in a translated paper. They are not identity evidence.
        refs=Counter(m for _,_,sentences in blocks for line in sentences
                     for m in re.findall(r"\b[А-ЯЁ]\. ([А-ЯЁ][а-яё]{4,})\b",line))
        excluded={papers.key(original),papers.key(name)}
        aliases={s.split()[-1].lower() for s in terms["terms"] if re.fullmatch(r"[А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]+",s)}
        ignored.update(aliases)
        names={w.lower() for w,count in refs.most_common(2) if count>=3}|aliases
        phrases=[s.lower() for s in terms["terms"]+terms["contrast"]
                 if papers.key(s) not in excluded and query_words([s],ignored)]
        topic=query_words(terms["terms"],ignored)
        other=query_words(terms["contrast"],ignored)-topic
        translated={stem for group in VOCABULARY if word_hits(group," ".join(phrases))
                    for stem in group} - topic - other
        focus=next(iter(phrases),None)
        citation=doc.get("citation")
        anchored_cite=re.compile(r"\b"+re.escape(surname)+r"(?:[,; ]+|\s*\()"+citation+r"\b",re.I) if citation else None
        mentions=sum(1 for _,_,sentences in blocks if any(
            surname and papers.matches(surname,s) or original and papers.matches(original,s) for s in sentences))
        incidental=doc.get("pmc") and doc.get("kind")==follow.DISCUSSION and mentions==1
        ranked=[]
        for section,position,sentences in blocks:
            for sent in sentences:
                if anchored_cite and not anchored_cite.search(sent):
                    continue
                norm=papers.key(sent)
                if norm in used or any(len(previous)>=40 and previous in norm for previous in used):
                    continue
                s=sent.lower()
                if incidental and not (original and papers.matches(original,sent) or
                        surname and papers.matches(surname,sent) or focus and " " in focus and focus in s):
                    continue
                matches=sum(t in s for t in phrases if " " in t)
                anchored=bool(focus and (focus in s or focus in section.lower()))
                direct=word_hits(topic,s)
                indirect=word_hits(other,s)
                cross=word_hits(translated,s)
                named=bool(surname and papers.matches(surname,sent) or word_hits(names,s))
                if re.match(r"^(?:It |This |These |They |Nor |Это |Они )",sent) and not named:
                    continue
                if re.search(r"\b(?:most cited|самых цитируемых|данной статье|статья посвящена|в статье|вышла в свет|перед нами не стоит|из поля зрения анализа)\b",s):
                    continue
                # A biographical mention in an interview is not an answer to a methodological question.
                if doc["kind"]==follow.INTERVIEW and (not re.search(r"\b(?:I|my|we|our)\b",sent)
                        or not (anchored or matches and direct>=2 or original and papers.matches(original,sent))
                        or "?" in sent):
                    continue
                topical=matches*4+2*min(direct,5)+min(indirect,4)+min(cross*2,4)
                if named and re.search(r"\b(?:не мог|причин|объясн|неспособн|в интерпретации|cannot|because|argu)",s):
                    topical+=4
                if anchored_cite:
                    topical+=4
                if topical<2 or not doc.get("stamp") and not (matches or direct>=2):
                    continue
                critical=bool(re.search(r"\b(?:argu|critic|cannot|rather|dilemma|limitat|objection|problem|крит|однако|причин|противореч)",s))
                score=topical+6*named+4*critical+14*bool(original and papers.matches(original,sent))
                score+=4*anchored+3*bool(focus and focus in s)
                if re.search(r"\b(?:следующ|following section|in this paper|в данной работе|статья посвящена)",s):
                    score-=6
                if re.search(r"\b(?:because|rather than|лежит в|поскольку|за сч[её]т)",s):
                    score+=4
                if re.search(r"\b(?:according to|interpretation|в интерпретации|с точки зрения|не могли|неспособност)",s):
                    score+=3
                if score<3:
                    continue
                used.add(norm)
                pin=section
                if doc.get("pmc"):
                    link=follow.article_link(doc["pmc"],sent)
                    pin+=f" · 段落起点 {position}"
                else:
                    link=doc["pdf"]+f"#page={position}"
                part=dict(title=sent,section=section,pin=pin,link=link,publication=doc["title"],
                          kind=doc["kind"],source=doc["source"],author=doc["author"],year=doc["year"],
                          doi=doc["doi"],url=doc["url"],license=doc["license"])
                ranked.append((score,part))
        # Prefer evidence from other sections before taking another sentence from the same one.
        ranked.sort(key=lambda x:-x[0])
        picks=[]
        for score,item in ranked:
            if (not any(p["section"]==item["section"] for p in picks)
                    or score>=max(7,ranked[0][0]*0.7) and len(picks)<2):
                picks.append(item)
                if len(picks)>=4:
                    break
        if len(picks)<4:
            picks.extend([item for _,item in ranked if item not in picks][:4-len(picks)])
        return done(picks,dict(doi=doc["doi"],author=doc["author"],title=doc["title"],**coverage))
    except net.ERRORS:
        notes.append(doc["author"]+" 的全文格式暂时无法核实。")
        return done()


def expand(state,actor,terms):
    items=list(state["_documents"].values())[:6]
    items.extend(new_articles(state,terms["terms"]+terms["contrast"],actor))
    items=items[:6]
    groups=[]
    coverage=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(lambda doc:search_document(doc,actor,state,terms),items))
    for notes,picks,report in results:
        state["notes"].extend(notes)
        if report:
            coverage.append(report)
        if picks:
            groups.append(picks)
    seen=set()
    selected=[]
    for turn in range(4):
        for group in groups:
            if len(group)<=turn or len(selected)>=10:
                continue
            row=group[turn]
            key=papers.key(row["title"])
            if key not in seen:
                seen.add(key)
                selected.append(row)
    state["scope"]=dict(terms=terms,coverage=coverage)
    if selected:
        # Keep the highest-ranked sentence from each document before using space for detail.
        # The stored selections must be identical to what reaches GLM.
        size=len(ai.pack({"task":"study","lines":["方向｜讨论","目标｜跨文献修订","书名｜"+state["title"],
            "待查｜"+state["followup"]["question"],"初答｜"+json.dumps(state["raw"],ensure_ascii=False)]}))+2300
        sent=[]
        for part in selected:
            cost=len(ai.pack(quote_line(part,6)))+1
            if size+cost<=15400:
                sent.append(part)
                size+=cost
        if not sent:
            state["notes"].append("初答和材料较长，暂时无法加入新的摘录。")
            return
        if len(sent)!=len(selected):
            state["notes"].append("已优先保留各篇最相关的原句。")
        # Interleave for fair selection, then keep each paper's citations contiguous for attribution.
        order={doi:i for i,doi in enumerate(dict.fromkeys(p["doi"] for p in sent))}
        state["followup"]["passages"]=sorted(sent,key=lambda p:order[p["doi"]])
        state["followup"]["wide"]=True
        state["_verified"]=stamp([state["receipt"],state["followup"]])
    else:
        state["notes"].append("未能从其他章节或论文定位相关原句。")


def quote_line(part,group):
    kind="访谈" if part["kind"]==follow.INTERVIEW else "论文"
    return f'依据｜全文 D{group} · {kind} · {part["author"]} ({part["year"]}) · {part["section"]} · {part["title"]}'


def quotes(state,lines):
    """Only immutable, revalidated selections can become numbered model evidence."""
    extra=state["followup"]
    if not eligible(state) or state.get("_verified")!=stamp([state["receipt"],extra]):
        return []
    groups={}
    seen=set()
    for part in extra["passages"]:
        doi=follow.identifier(part["doi"])
        if (not doi or part["url"]!="https://doi.org/"+doi or part["kind"] not in LABEL
                or part["title"] in seen or follow.clean(part["title"],390)!=part["title"]
                or not follow.clean(part["author"],70) or not follow.clean(part["section"],120)
                or not re.fullmatch(r"\d{4}",part["year"])):
            return []
        if part["source"]=="Europe PMC":
            if not follow.policy()[1] or part["license"].lower() not in ("cc by","cc0"):
                return []
        elif not (part["source"]=="Crossref" and follow.policy()[2] and src.enabled("crossref")
                  and papers.LICENSE.fullmatch(part["license"]) and net.pdf_host(part["link"].split("#")[0])):
            return []
        seen.add(part["title"])
        group=groups.setdefault(doi,len(groups)+1)
        lines.append(quote_line(part,group))
    if not (1<=len(groups)<=6 and 1<=len(seen)<=10):
        return []
    return lines if len(ai.pack({"task":"study","lines":lines}))<=15400 else []


def revision_sections(raw):
    labeled=re.sub(r"(?m)^[ \t]*(?:#{1,3} +)?(?:\*\*)?(补查答复|修订稿|策展建议|改动说明)(?:\*\*)?[：:]?[ \t]*$",r"【\1】",raw.strip())
    return re.fullmatch(r"【补查答复】(.+?)【修订稿】(.+?)【策展建议】(.+?)【改动说明】(.+)",labeled,re.S)


def source_warnings(parts,added,original_count,original=()):
    """Conservative review hints. A citation marker alone cannot prove attribution."""
    if not parts:
        return []
    warnings=[]
    authors={item.get("author","") for item in (*original,*added) if item.get("author")}
    # PMC often supplies family name plus initials. Never merge authors with a shared surname.
    short={name:re.sub(r"(?: [A-Z]\.)+$","",name) for name in authors}
    counts=Counter(short.values())
    by_id={i+1:r for i,r in enumerate(original)}
    by_id.update({i+1+original_count:r for i,r in enumerate(added)})
    section=""
    for sentence in re.split(r"[。！？\n]",parts[1]+"\n"+parts[2]+"\n"+parts[3]+"\n"+parts[4]):
        if not sentence.strip():
            section=""
            continue
        named={name for name in authors if re.search(r"(?<![A-Za-z])"+re.escape(
            short[name] if counts[short[name]]==1 else name)+r"(?![A-Za-z])",sentence,re.I)}
        if len(named)==1 and not re.search(r"\[\d+\]",sentence) and len(sentence.strip())<56:
            section=next(iter(named))
        if len(named)>1:
            section=""
            # Two authors in one sentence may be compared. A claim that one *cites* the other
            # additionally requires that the first publication actually names the second.
            voices=sorted(named,key=lambda n:sentence.lower().find(short[n].lower()))
            for speaker,other in zip(voices,voices[1:]):
                start=sentence.lower().find(short[speaker].lower())+len(short[speaker])
                end=sentence.lower().find(short[other].lower(),start)
                if re.search("；|，而|，另|。|相比之下|[，,]后者|[，,]前者|[，,]分别|以及|和$",sentence[start:end]) or not re.search(
                        r"转述|援引|引述|引用|引自|回应|反驳|批评|批判|赞同|继承",sentence[start:end]):
                    continue
                ids={int(v) for v in re.findall(r"\[(\d{1,4})\]",sentence)}
                own=[by_id[i] for i in ids if i in by_id and by_id[i].get("author")==speaker]
                years=[str(by_id[i]["year"]) for i in ids if by_id.get(i,{}).get("author")==other and by_id[i].get("year")]
                if not any(papers.matches(short[other],r.get("title","")) for r in own):
                    note=f"没有找到 {speaker} 引用或评论 {other} 的原句。"
                    if own and years and all(r.get("year") and min(years)>str(r["year"]) for r in own):
                        note+=f"{speaker} 的文章发表更早。"
                    warnings.append(note)
        name=next(iter(named)) if len(named)==1 else section
        ids={int(n) for n in re.findall(r"\[(\d{1,4})\]",sentence)}
        if not name or not ids:
            continue
        others=sorted(i for i in ids if by_id.get(i,{}).get("author") not in ("",None,name))
        if others:
            markers="".join(f"[{i}]" for i in others)
            sources="、".join(dict.fromkeys(by_id[i]["author"] for i in others))
            warnings.append(f"请核对 {name} 的署名。{markers} 出自 {sources} 的文章，可能混淆了观点归属。")
            break
    for sentence in re.split(r"[。！？\n]",parts[1]+"\n"+parts[2]+"\n"+parts[3]):
        ids={int(n)-original_count-1 for n in re.findall(r"\[(\d{1,4})\]",sentence)}
        if not ids or any(i<0 or i>=len(added) for i in ids):
            continue
        excerpts=[added[i] for i in sorted(ids)]
        text=" ".join(p.get("title","") for p in excerpts)
        markers="".join(f"[{i+original_count+1}]" for i in sorted(ids))
        if (re.search(r"\b(?:on|upon) which [^,.]{3,82} (?:are|is|were|was) based\b",text,re.I)
                and re.search(r"(?:主义|理论|学说|学派|范式)(?:[（(，,]|是|建立在|基于|依赖|以){1,3}.{0,20}方法.{0,6}(?:为基础|基础上|为依据)|"
                              r"(?:建立在|基于|依赖|以).{1,20}方法(?:基础上|为基础)?的.{0,7}(?:主义|学说|范式)",sentence)):
            warnings.append(f"请核对 {markers} 中的依存方向。这里可能把方法与理论基础说反了。")
        if re.search(r"[\w-]+\s+(?:argued|noted|suggested|contended) that\b",text,re.I) and re.search(r"转述(?:了|过| )",sentence):
            if not any(re.search(r"(?<![A-Za-z])"+re.escape(short[item["author"]])+r"(?![A-Za-z])",sentence,re.I)
                       for item in excerpts if item.get("author")):
                warnings.append(f"请核对 {markers} 的引述关系。表述中没有写清哪位论文作者在转述。")
        if (len(re.sub(r"\[\d{1,4}\]","",sentence).strip())>=6 and re.search(r"’s point of view:\s*[“\"]|according to [^,.]{2,45},\s*[“\"]",text,re.I)
                and not re.search("转述|援引|引述|提到|引文|引用|原话|引自|引了|引证|所引|据.{1,12}说",sentence)):
            warnings.append(f"请核对 {markers} 的说话人。原文引述了他人，不能直接归给论文作者。")
        if (re.search(r"(?:批评|批判(?!实在论)|反驳|回应|质疑)",sentence)
                and not re.search(r"无法|尚未|未能|不能|并非|没有|未直接|未提供|未见|难以|不足|不宜|不代表",sentence)
                and not re.search(r"critici|critique|challenge|objec|refut|disagree|respond|response|repl(?:y|ied)|критик|критич|возраж|批评|批判|质疑|回应|反驳",text,re.I)):
            warnings.append(f"请核对 {markers} 中谁在评论谁。提出不同解释，不一定是在直接批评或回应。")
    return list(dict.fromkeys(warnings))


def check_sources(raw,added,original_count,original=()):
    parts=revision_sections(raw)
    body=parts[2] if parts else ""
    ids={int(k)-original_count-1 for k in re.findall(r"\[(\d{1,4})\]",body)}
    used=[added[i] for i in sorted(ids) if 0<=i<len(added)]
    def independent(rows):
        return min(len({papers.key(r[k]) for r in rows}) for k in ("doi","author","publication"))
    warnings=source_warnings(parts,added,original_count,original)
    claims=re.split(r"[。！？\n]",body+(parts[1] if parts else ""))
    if any(re.search(r"(?:以|进而|从而|明确|作出|做出|本人|作者|曾经|早已)(?:回应|反驳|答复)了?|(?:书中|原著|原书).{0,22}(?:明确界定|明确提出|并未|从未)",sentence)
           and not re.search(r"预设|无法确认|不能确认|不能确定|无法核实|并未提供|尚不清楚|不能推断|尚无证据|未见|无法判断",sentence)
           for sentence in claims):
        warnings.append("补查材料没有原书全文。请核实原书如何表述、作者是否回应过批评。")
    if len(re.findall(r"不属于修订稿结构|已移除|初答中.{1,40}初答中",raw))>3:
        warnings.append("回答反复列出删改过程，建议只对照原文。")
    if independent(added)<2:
        return warnings+["只有一组可用的补查材料，尚不能跨来源印证。"]
    if independent(used)<2:
        return warnings+["修订正文还没有对照两份不同作者的原文。"]
    if len({r["doi"] for r in used if r["kind"]!=follow.INTERVIEW})<2:
        return warnings+["请区分采访中的回忆与论文的判断，目前还缺另一篇研究的直接支持。"]
    return warnings


def focus_warning(raw,question,rows,added,terms):
    """The short answer must address its starting source or new evidence on the same question."""
    parts=revision_sections(raw)
    if not parts:
        return []
    def ids(value):
        return {int(n) for n in re.findall(r"\[(\d{1,4})\]",value)}
    origins={r.get("doi") for i,r in enumerate(rows,1) if i in ids(question) and r.get("doi")}
    if not origins or not any(r.get("doi") in origins for r in added):
        return []
    used=[r for i,r in enumerate(added,len(rows)+1) if i in ids(parts[1])]
    focus=next(iter(terms.get("terms",[])),"")
    if any(r.get("doi") in origins or len(focus)>=6 and papers.matches(focus,r["title"]) for r in used):
        return []
    return ["补查答复没有对照问题所指的论文，也未引用直接讨论这项问题的新摘录。"]


def accept_check(raw,previous,rows,added,limited):
    """A second model opinion never waives the same attribution and coverage tests."""
    parts=revision_sections(raw)
    if (limited or not parts or raw.strip()==previous.strip() or len(raw.encode())>6400 or ai.SENSITIVE.search(raw)
            or check_sources(raw,added,len(rows),rows)):
        return False
    def cited(text):
        return {int(n) for n in re.findall(r"\[(\d{1,4})\]",text)}
    all_ids=cited(raw)
    original=set(range(1,len(rows)+1))
    extra=set(range(len(rows)+1,len(rows)+len(added)+1))
    if (not all_ids.issubset(original|extra) or not cited(parts[1])&extra or not cited(parts[2])&original
            or not cited(parts[2])&extra or not cited(parts[3]) or not cited(parts[4])):
        return False
    old=revision_sections(previous)
    def documents(text):
        return {added[n-len(rows)-1]["doi"] for n in cited(text)&extra}
    if old and not documents(old[2]).issubset(documents(parts[2])):
        return False
    return True

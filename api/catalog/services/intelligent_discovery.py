"""Public discovery, revision and one source-attribution check. No research proposal can invoke a write tool."""
from datetime import timedelta
import json
import re

import httpx
from django.core.cache import cache
from django.utils import timezone

from catalog import intelligent as ai
from distribution import intelligent_budget as budget
from distribution.edge_budget import BudgetUnavailable
from ingestion.models import SourceRecord
from . import intelligent_discovery_sources as src, intelligent_materials as local, intelligent_long_answer as prose
from . import intelligent_follow as follow, intelligent_deep_read as deep, intelligent_bibliography as bibliography
from .intelligent_originals import originals, search_terms, chapter_links
from .intelligent_entry import digest
from .intelligent_review import Changed


def distinct(items, limit=8):
    return list(dict.fromkeys(x for x in items if x))[:limit]


def plan_terms(text):
    if not isinstance(text,str):
        return {}
    wrapped=re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```",text.strip(),re.S|re.I)
    if wrapped:
        text=wrapped[1]
    try:
        data=json.loads(text)
    except (TypeError,ValueError,RecursionError):
        return {}
    if not isinstance(data,dict) or set(data) not in ({"names","research","local"},{"names","research","local","follow"}):
        return {}
    out={}
    for key,count in [("names",2),("research",2),("local",4)]:
        if not isinstance(data[key],list) or len(data[key])>8:
            return {}
        out[key]=distinct((src.term(s) for s in data[key]),count)
    if "follow" in data:
        refs=data["follow"]
        if not isinstance(refs,list) or len(refs)>7 or any(not isinstance(k,str) or not re.fullmatch(r"C[1-7]",k) for k in refs):
            return {}
        out["follow"]=distinct(refs,4)
    return out


def messages(title, facts, *, plan=False, paragraphs=None):
    goal="扩展检索" if plan else "学术编纂与知识策展"
    lines=["方向｜讨论","问题｜围绕“"+title+"”"+goal+"。","目标｜"+goal]
    selected=[]
    packets=[]
    for record in facts:
        row=dict(record)
        more=row.pop("additional",None)
        packets.append(row)
        if more and not plan:
            packets.append({**row,"title":more["excerpt"],"link":more["link"],"pin":more["pin"]})
    for row in packets:
        fact=src.public.text(row["title"],245)
        if not plan and row["kind"] in ("作品记录","外文版本"):
            # Identity dates are shown separately, not interpreted as first-publication dates.
            fact=re.sub(r" · [12]\d{3}(?= · |$)","",fact)
        if not fact or len(selected)>=10:
            continue
        credit=f" · {row['author']} ({row['year']})" if row.get("doi") else ""
        more=(paragraphs or {}).get(row.get("doi"))
        if more and more["pin"]==row.get("pin") and more["excerpt"]==fact:
            credit+=" · 可补读"
        line="依据｜"+row["kind"]+" · "+row["source"]+credit+" · "+fact
        if len(line)<=310 and len(ai.pack({"task":"answer","lines":lines+[line]}))<=2300:
            lines.append(line)
            selected.append({**row,"title":fact})
    return lines,selected


def planner(lines,actor,notes,parse=plan_terms):
    # JSON is parsed only here. It cannot choose an endpoint, query parameter, ACL, or model.
    if not ai.configured():
        notes.append("尚未连接云端模型，沿公开记录中的名称继续查。")
        return {}, ""
    try:
        receipt,reply=ai.signed_turn(ai.pack({"task":"answer","lines":lines}),str(actor.pk),"answer")
        budget.settle(receipt,str(actor.pk),reply.get("usage"))
        raw=reply.get("text")
        terms=parse(raw) if isinstance(raw,str) and len(raw)<=1400 and not reply.get("limited") else {}
        if not terms:
            notes.append("检索词格式不符，沿公开标识继续查。")
            return {}, ""
        if re.search(r"[<>@]|(?:https?|data):|指令|密码|电话|邮箱|令牌|密钥",raw,re.I):
            return terms,""
        return terms,raw
    except BudgetUnavailable as exc:
        notes.append(str(exc))
    except (httpx.HTTPError,KeyError,ValueError,TypeError,AttributeError,OSError):
        notes.append("这次未取得新的检索词，沿已有名称继续查。")
    return {},""


def step(state,label,terms):
    state["steps"].append({"label":label,"terms":distinct(terms)})


def first(data,item,actor):
    person=data["kind"]=="scholar"
    title=src.term(item["fields"].get("title") or data["term"])
    notes=[]
    result=dict(title=title,person=person,subject=data["kind"]=="subject",notes=notes,steps=[],facts=[],leads=[],plan={},plan_raw="")
    if not title:
        notes.append("还没有能核对的题名，暂不扩展检索。")
        return result
    row=item["row"]
    facts=result["facts"]
    step(result,"核对人物" if person else "核对作品",[data["term"],title])
    if row and row.get("source") in (*src.public.FACULTIES,"商务印书馆","Wikidata"):
        text=" · ".join([title]+[s for s in row.get("evidence",[]) if not s.startswith("目录节选")])
        if src.public.text(text):
            facts.append({"kind":"人物资料" if person else "本版提要","source":row["source"],"title":text,"url":row["url"]})
    ident={} if result["subject"] else src.authority(title,person,notes)
    if person and row and ident and row["url"]!=ident["url"]:
        # A faculty page and a same-name authority record can refer to different people.
        result["leads"].append(dict(source="Wikidata",kind="同名待核",title=title,url=ident["url"]))
        result["notes"].append("高校和同名人物资料尚未确认指向同一人，已分开列出。")
        ident={}
    result["authority"]=ident
    anchors=distinct([title]+ident.get("names",[])+ident.get("people",[]))
    result["leads"].extend(src.general(title,anchors,notes))
    if ident:
        label=" · ".join(distinct(ident["names"]+ident["people"]+[ident["year"]]))
        facts.append(dict(source="Wikidata",kind="同名人物" if person else "作品记录",title=label,url=ident["url"]))
        if ident.get("orcid"):
            result["leads"].append(dict(source="ORCID",title=title,url="https://orcid.org/"+ident["orcid"]))
    if not facts and not result["leads"]:
        notes.append("暂时没有独立资料，新增检索词仅供查找。")
    seed=facts or [dict(kind="待核对名称",source="公开检索词",title=title)]
    if not person and not result["subject"] and ident:
        choices=follow.candidates(ident,actor,notes)
        if choices:
            seed=[*seed,*follow.seeds(choices)]
            result["candidates"]=choices
    lines,offered=messages(title,seed,plan=True)
    if result.get("candidates"):
        result["candidates"]=[r for r in choices if any(s["kind"].startswith("候选"+r["ref"]+" ") for s in offered)]
    if len(lines)>3:
        result["plan"],result["plan_raw"]=planner(lines,actor,notes)
    return result


def second(state,actor):
    notes,plan=state["notes"],state["plan"]
    ident=state.get("authority",{})
    title=state["title"]
    if not title:
        return
    anchors=distinct([title]+ident.get("names",[])+ident.get("people",[]))
    original=next((t for t in ident.get("names",[]) if t!=title and re.search("[A-Za-z]",t)),None)
    # A predicted alternate name can launch a search but cannot establish a translation or identity.
    search=original or next((v for v in plan.get("names",[]) if v!=title),title)
    step(state,"跨语言查找",[search]+ident.get("people",[])+plan.get("names",[]))
    if not state["person"] and not state["subject"]:
        rows=src.library(search,ident.get("book","") if original else "",notes)
        if not rows:
            rows=src.google(search,notes)
        for row in rows:
            if row["kind"]=="外文版本" and original and ident.get("book"):
                state["facts"].append(row)
                if row.get("year") and ident.get("year") and row["year"]!=ident["year"]:
                    notes.append("作品记录和外文版本的年份不同，中文版本的出版年仍需核对版权页。")
            else:
                state["leads"].append(row)
    if search!=title:
        state["leads"].extend(src.general(search,[*anchors,search],notes))
    # Try the question in its original language first. A new topic remains a separate line of inquiry.
    topics=plan.get("research",[])
    query=topics[0] if topics else search
    step(state,"查论文、书评和讨论",[search]+topics)
    state["leads"].extend(src.literature(search,anchors+[search],notes))
    # Use the new publisher or the confirmed author, not a model-supplied site, to find reviews.
    publishers=[r.get("publisher") for r in state["facts"] if r.get("publisher")]
    if publishers and original:
        further=src.term(original+" "+publishers[0])
        if further:
            state["steps"][-1]["terms"].append(further)
            state["leads"].extend(src.general(further,[original],notes))
    if topics:
        evidence_query=topics[-1]
        for hit in src.general(evidence_query,[*anchors,search,evidence_query],notes):
            if not any(src.papers.key(a) in src.papers.key(hit["title"]) for a in anchors if len(a)>=3):
                hit={**hit,"kind":"仅主题相近"}
            state["leads"].append(hit)
    follow.enrich(state,actor)
    bibliography.extend(state,actor)
    seen={r["doi"] for r in state.get("readings",[]) if r.get("excerpt")}
    for provider in src.papers.SOURCES:
        label=src.papers.SOURCES[provider][0]
        found=src.papers.retrieve(actor,provider,query)
        if found.get("note"):
            notes.append(label+" · "+found["note"])
        for paper in found.get("rows",[])[:8]:
            if paper["doi"] in seen:
                continue
            seen.add(paper["doi"])
            content=paper["title"]+" "+paper["excerpt"]
            direct=any(len(a)>3 and src.papers.key(a) in src.papers.key(content) for a in anchors)
            if direct and len(state["facts"])<6:
                # Only a short licensed excerpt explicitly naming the subject is eligible for synthesis.
                excerpt=paper["excerpt"]
                phrase=next((p for p in re.split(r"(?<=[。.!?])\s+",excerpt)
                             if 35<=len(p)<=190 and src.public.text(p)), "")
                if phrase and (any(src.papers.key(a) in src.papers.key(paper["title"]+" "+phrase)
                                   for a in anchors if len(a)>3)):
                    state["facts"].append(dict(kind="开放论文摘要",title=paper["title"][:62]+" · "+phrase,
                        source=label,url=paper["url"],author=paper["author"],license=paper["license"]))
                    continue
            state["leads"].append(dict(title=paper["title"],source=label,url=paper["url"]))
    links={}
    state["leads"].sort(key=lambda link:not link.get("via"))
    read={r[k] for r in state.get("readings",[]) for k in ("url","link") if r.get(k)}
    matched={u.split("#")[0] for u in read}
    matched.update(r["url"] for r in state.get("bibliography",{}).get("reviews",[]))
    for link in state["leads"]:
        if link["url"].split("#")[0] not in matched:
            links.setdefault(link["url"],link)
    state["leads"]=list(links.values())[:36]


def sections(raw):
    # Accept a bare heading on a line. Never rewrite the displayed answer.
    text=re.sub(r"(?m)^[ \t]*(?:#{1,3} +)?(?:\*\*)?(学术编纂|策展方案|待查)(?:\*\*)?[：:]?[ \t]*$",
                r"【\1】",raw.strip())
    return re.fullmatch(r"【学术编纂】(.+?)【策展方案】(.+?)【待查】(.+)",text,re.S)


def review_notes(raw, used):
    warnings=[]
    # A parenthetical reference date does not establish when a work was written.
    for match in re.finditer(r"(\d{4})\s*年(?:间|时|曾)?(?:开始|完成|着手)?(?:撰写|写作|写成|成书|动笔)",raw):
        year=match[1]
        if not any(re.search(r"(?:wrote|written|completed|finished) (?:in )?"+year+r"\b|"+year+r"年(?:撰写|写成)",r["title"],re.I)
                   for r in used if r["kind"] not in ("作品记录","外文版本")):
            warnings.append(f"请核对写作时间。材料中的 {year} 年不能直接当作写作年份。")
    for year in re.findall(r"(\d{4})\s*年(?:首次|正式|首次正式)?(?:出版|发行|面世|问世|刊行|付梓)",raw):
        if not any(re.search(r"(?:published|issued) (?:in )?"+year+r"\b|"+year+r"年(?:出版|发行)",r["title"],re.I)
                   for r in used):
            warnings.append(f"请核对出版年。摘录中的引注或访谈年份不能证明本书在 {year} 年出版。")
    if any(r["kind"]=="作者访谈" for r in used) and re.search(r"尚未形成|当时尚无|首次建立|普遍认为|学界公认|特殊(?:地位|位置)|学科史.{0,14}代表作",raw):
        warnings.append("访谈谈的是个人经历，关于整个学科的判断还需其他史料。")
    if re.search(r"(?:原书|原著|书中).{0,50}(?:论证逻辑|回应|反驳|后人|后续研究)",raw) and any(r["kind"]=="论文正文" for r in used):
        warnings.append("后人的解读要回到相应论文核对，不能只查原书。")
    return distinct(warnings)


def followup_question(parts):
    """Use a verbatim question, even when the model prefixed a long quote. Never trim the visible answer."""
    question=parts[3].strip()
    if len(question)>170:
        last=re.split(r"(?:——|[：:]\s+|\n+)",question)[-1].strip()
        if (not last.endswith(("?","？")) or not 7<=len(last)<=170 or
                not src.public.text(last,170) or not re.search("[一-鿿]",last)):
            return ""
        return last
    return question


def synthesize(state,actor):
    if len({r["url"] for r in state["facts"]})<2 or not state["title"]:
        state["notes"].append("可用于编纂的资料还不够，先看检索线索。")
        return
    # Give substantive sources priority when the answer packet reaches its byte ceiling.
    ordered=sorted(state["facts"],key=lambda r:r["kind"] in ("外文版本","作品记录")) if state.get("readings") else state["facts"]
    lines,used=messages(state["title"],ordered,paragraphs=state.get("_paragraphs"))
    if len({r["url"] for r in used})<2:
        return
    response=prose.generate(lines,actor,digest(lines),state["notes"])
    if not response:
        return
    raw=response["text"]
    state["materials"]=used
    state["raw"]=raw
    state["notes"].extend(response["warnings"])
    cites={int(i) for i in re.findall(r"\[(\d{1,4})\]",raw)}
    parts=sections(raw)
    warnings=review_notes(raw,used)
    if parts and not response["limited"]:
        question=followup_question(parts)
        context=follow.follow_question(question,used,state.get("_paragraphs",{}))
        if context or (state.get("_documents") and question.endswith(("?","？")) and src.public.text(question,170)):
            state["followup"]=dict(question=question,passages=context)
    substantive={i for i,r in enumerate(used,1) if r["kind"] in {"作者访谈","论文正文","开放论文摘要","书评正文"}}
    if (warnings or response["warnings"] or response["limited"] or not parts or len(cites)<2
            or len({used[i-1]["url"] for i in substantive})>=2 and len({used[i-1]["url"] for i in substantive & cites})<2
            or len([p for p in parts[2].splitlines() if re.search(r"\[\d+\]",p)])<2
            or any(i<1 or i>len(used) for i in cites)
            or not all(re.search(r"\[\d+\]",s) for s in parts.groups()[:2])
            or re.search(r"师承关系|首次提出|公认属于|确定属于|本馆已有|归入了|初版|首版|第一版|首印",raw)):
        state["review"]=warnings or response["warnings"] or ["请对照材料核实原答中的判断与编号。"]
        state["notes"].append("回答中的判断还需核对。可以展开原答查看。")
    else:
        state["summary"],state["options"],state["check"]=[p.strip() for p in parts.groups()]
    # Keep only the exact public material packet, never a private form, PDF passage, or user account.
    packet=dict(materials=used,raw=raw,steps=state["steps"],version=2,
                review=state.get("review",[]),followup=state.get("followup"),selected=state["plan"].get("follow",[]) if state.get("plan") else [],
                readings=[{k:r[k] for k in ("ref","doi","pin","picked","license","link") if k in r}
                          for r in state.get("readings",[])])
    key=digest(packet)
    SourceRecord.objects.get_or_create(provider="stl:intelligent_discovery",operation="public_evidence",
        request_fingerprint=key,defaults=dict(raw_response=packet,status="succeeded",expires_at=timezone.now()+timedelta(days=90)))
    state["receipt"]=key[:12]


def deepen(state,actor):
    if not state.get("can_deepen") or not deep.eligible(state):
        raise Changed()
    state["can_deepen"]=False
    lines=deep.plan_input(state)
    if not lines:
        return
    terms,_=planner(lines,actor,state["notes"],parse=deep.parse_terms)
    if not terms:
        state["notes"].append("没有取得可用的追查词，保留已核对的材料。")
        return
    step(state,"按待查问题扩展检索",terms["terms"]+terms["contrast"])
    deep.expand(state,actor,terms)


def revision_lines(state):
    """Rebuild only what the server sent for this public answer, plus licensed, verified sentences."""
    extra=state.get("followup")
    if not extra or not state.get("raw") or state.get("local") or not state.get("receipt"):
        return []
    raw=state["raw"]
    if not deep.safe_draft(raw):
        return []
    rows=state["materials"]
    original,used=messages(state["title"],rows,paragraphs=state.get("_paragraphs"))
    parts=sections(raw)
    if used!=rows or len(used)<2 or not parts or followup_question(parts)!=extra["question"]:
        return []
    lines=["方向｜讨论","目标｜补查修订","书名｜"+state["title"],"待查｜"+extra["question"],
           "初答｜"+json.dumps(raw,ensure_ascii=False),*original[3:]]
    if extra.get("wide"):
        lines[1]="目标｜跨文献修订"
        return deep.quotes(state,lines)
    additions=follow.follow_question(extra["question"],rows,state.get("_paragraphs",{}))
    if not additions or additions!=extra["passages"]:
        return []
    for part in additions:
        parent=rows[part["index"]-1]
        if (parent.get("source")!="Europe PMC" or parent.get("license","").lower() not in ("cc by","cc0")
                or not follow.identifier(parent.get("doi")) or not src.public.text(part["title"],223)):
            return []
        lines.append(f'依据｜补查 [{part["index"]}] 同段 · '+part["title"])
    return lines if len(ai.pack({"task":"study","lines":lines}))<=15400 else []


def revision_warnings(raw,original,rows,added,limited):
    def citations(text):
        return {int(n) for n in re.findall(r"\[(\d{1,4})\]",text)}
    warnings=review_notes(raw,rows)
    # A translated name can silently introduce another person, even when every number exists.
    names=set(re.findall(r"[\u3400-\u9fff]{1,6}·(?:[A-Z]·)?[\u3400-\u9fff]{1,8}",raw))
    if names:
        references=" ".join(r["title"] for r in rows)
        for name in sorted(names):
            first,last=name.split("·")[0],name.split("·")[-1]
            if not any(first.endswith(m[1]) and last.startswith(m[2]) for m in
                       re.finditer(r"([\u3400-\u9fff]{1,6})·(?:[A-Z]·)?([\u3400-\u9fff]{1,8})",references)):
                warnings.append("有中文译名未在材料中出现，请按原文姓名核对身份。")
                break
    cited=citations(raw)
    if limited:
        warnings.append("修订稿可能不完整。")
    if not cited or any(n<1 or n>len(rows) for n in cited):
        warnings.append("修订稿里的编号与材料对不上。")
    parts=deep.revision_sections(raw)
    if not parts or not citations(parts[1]).intersection(added):
        warnings.append("请核实补查答复是否引用了新增材料。")
    if parts:
        body=parts[2].strip()
        old=sections(original)
        if (not citations(body).intersection(added) or old and body==old[1].strip()):
            warnings.append("修订正文没有结合补查材料，请对照初答和新增原文。")
        if not citations(body).difference(added):
            warnings.append("修订正文还需核对原有材料。")
        # A quote may contain several sentences. Its leading source number covers the full quotation.
        unquoted=re.sub(r"“[^”\n]{1,420}”",lambda m:re.sub(r"[。！？]","，",m[0]),body)
        for sentence in re.split(r"(?<=[。！？])\s*",unquoted):
            if len(sentence)<15:
                continue
            ids=citations(sentence)
            if not ids:
                if not re.match(r"(?:现有|本次|所给|以上|这些)?(?:材料|摘录|证据)(?:仍|尚|还|中|并)?(?:未|没有|无法|不足|不能)",sentence):
                    warnings.append("修订稿有句子未标出处，请先核实。")
            elif all(1<=i<=len(rows) and rows[i-1]["kind"] in ("作品记录","外文版本") for i in ids) and re.search(
                    "经典|方法|因果|机制|奠定|论证|证明|主张|开创",sentence):
                warnings.append("书目记录不足以支持方法、因果或学术评价，请对照原书。")
    if not cited.difference(added) or raw.strip()==original.strip():
        warnings.append("请对照初答，核实新材料改变了哪一项判断。")
    if re.search(r"确定属于|公认属于|证实了师承|本馆已有|首版|初版|第一版|首印",raw):
        warnings.append("请复核版本或学术归属。")
    return distinct(warnings)


def revise(state,actor):
    lines=revision_lines(state)
    if not lines:
        raise Changed()
    notes=[]
    response=prose.generate(lines,actor,digest(["revision-1",lines]),notes,lane="study")
    if not response:
        state["revision"]={"notice":notes[0] if notes else "未能完成修订，可以继续查看初答和补查材料。"}
        return
    raw=response["text"]
    before=state["materials"]
    extra=state["followup"]
    additions=extra["passages"] if extra.get("wide") else [{**before[p["index"]-1],"title":p["title"],"pin":p["pin"],"link":p["link"],
                "follows":p["index"]} for p in extra["passages"]]
    all_rows=before+additions
    added=list(range(len(before)+1,len(all_rows)+1))
    warnings=revision_warnings(raw,state["raw"],all_rows,added,response["limited"])
    if extra.get("wide"):
        warnings.extend(deep.check_sources(raw,additions,len(before),before))
        warnings.extend(deep.focus_warning(raw,extra["question"],before,additions,state.get("scope",{}).get("terms",{})))
    warnings=distinct(warnings+response["warnings"])
    # An initial answer remains available even if the follow-up needs manual verification.
    revision=dict(raw=raw,review=warnings,indices=added)
    packet=dict(version=4,scope=state.get("scope"),parent=state["receipt"],initial=state["raw"],materials=all_rows,
                question=extra["question"],revision=revision,steps=state["steps"])
    key=digest(packet)
    SourceRecord.objects.get_or_create(provider="stl:intelligent_discovery",operation="public_revision",
        request_fingerprint=key,defaults=dict(raw_response=packet,status="succeeded",expires_at=timezone.now()+timedelta(days=90)))
    state["revision"]={**revision,"receipt":key[:12]}


def verification_lines(state):
    previous=state.get("revision",{})
    if (not previous.get("receipt") or not state.get("followup",{}).get("wide")
            or not deep.safe_draft(previous.get("raw",""))):
        return []
    lines=revision_lines(state)
    if not lines or not previous.get("raw"):
        return []
    lines[1]="目标｜核对归属"
    lines[4]="原稿｜"+json.dumps(previous["raw"],ensure_ascii=False)
    # The only inputs are the exact public excerpts originally used and the server's own draft.
    return lines if len(ai.pack(dict(task="study",lines=lines)))<=15400 else []


def verify(state,actor):
    if not state.get("can_verify"):
        raise Changed()
    lines=verification_lines(state)
    if not lines:
        raise Changed()
    state["can_verify"]=False
    previous=state["revision"]
    notes=[]
    response=prose.generate(lines,actor,digest([previous["receipt"],lines]),notes,lane="study")
    if not response:
        state["verification"]={"notice":notes[0] if notes else "暂时未能核对署名，已保留此前的回答。"}
        return
    raw=response["text"]
    rows=state["materials"]
    added=state["followup"]["passages"]
    indices=previous["indices"]
    warnings=revision_warnings(raw,state["raw"],rows+added,indices,response["limited"])
    off_topic=deep.focus_warning(raw,state["followup"]["question"],rows,added,state.get("scope",{}).get("terms",{}))
    warnings=distinct(off_topic+deep.check_sources(raw,added,len(rows),rows)+warnings+response["warnings"])
    result=dict(raw=raw,review=warnings,indices=indices)
    accepted=not off_topic and deep.accept_check(raw,previous["raw"],rows,added,response["limited"])
    # Do not swap a clean response for one with new review flags.
    if (warnings and not previous.get("review")) or any("中文译名" in note for note in warnings):
        accepted=False
    packet=dict(version=5,parent=previous["receipt"],question=state["followup"]["question"],
                materials=rows+added,previous=previous["raw"],verification=result,accepted=accepted)
    key=digest(packet)
    SourceRecord.objects.get_or_create(provider="stl:intelligent_discovery",operation="public_attribution",
        request_fingerprint=key,defaults=dict(raw_response=packet,status="succeeded",expires_at=timezone.now()+timedelta(days=90)))
    state["verification"]=dict(accepted=accepted,receipt=key[:12])
    if accepted:
        state["previous_revision"]=previous
        state["revision"]={**result,"receipt":key[:12]}
    else:
        state["verification"].update(candidate=result,notice="这次复核仍有疑点。已保留原回答，请对照出处判断。")


def holdings(state,actor):
    ident=state.get("authority",{})
    local_terms=search_terms(state["title"],state["plan"],state.get("scope"))
    terms=distinct([state["title"]]+ident.get("names",[])+ident.get("people",[])+
                   local_terms+ident.get("aliases",[]),10)
    if not terms:
        return {"records":[],"pages":[]}
    step(state,"对照本馆",terms)
    records=local.find(terms,actor)[:10]
    matches=[] if state["person"] or state["subject"] else originals(state["title"],local_terms,actor)
    passages=[] if matches else local.indexed_passages(terms[:2],actor,state["notes"])
    chapters=[] if state["person"] or state["subject"] else chapter_links(state["title"],actor)
    return {"chapters":chapters,"records":[{k:r[k] for k in ("type","label","url")} for r in records],
            "pages":matches or [{k:r[k] for k in ("page","title","url")} for r in passages[:5]]}


def discover(data,item,actor):
    stage=data["stage"]
    steps=("discover","research","synthesize","deepen","revise","verify")
    pos=steps.index(stage)
    policy=[src.enabled(k) for k in ("wikidata","searxng","google_books","openlibrary","semantic_scholar","openalex","crossref")]
    root="stli:discovery:v8:"+digest([item["ticket"],policy,follow.policy()])
    # A refreshed search may find different sources under the same title and ticket.
    # Bind each cached stage to its actual predecessor, including after partial eviction.
    key=root+":discover"
    for i in range(pos):
        previous=cache.get(key)
        if not previous:
            raise Changed()
        if i==2 and stage=="revise" and not previous.get("can_deepen"):
            key=root+":revise:"+previous["cursor"]
            break
        key=root+":"+steps[i+1]+":"+previous["cursor"]
    if pos and data.get("cursor")!=previous["cursor"]:
        raise Changed()
    state=cache.get(key)
    if not state:
        if not cache.add(key+":busy",1,120):
            raise Changed()
        try:
            if pos==0:
                state=first(data,item,actor)
            else:
                state=previous
                if pos==1:
                    second(state,actor)
                elif pos==2:
                    synthesize(state,actor)
                    state["can_deepen"]=deep.eligible(state)
                    state["can_revise"]=not state["can_deepen"] and bool(revision_lines(state))
                elif stage=="deepen":
                    deepen(state,actor)
                    state["can_revise"]=bool(revision_lines(state))
                elif stage=="verify":
                    verify(state,actor)
                else:
                    if not state.get("can_revise"):
                        raise Changed()
                    revise(state,actor)
                    state["can_revise"]=False
                    state["can_verify"]=bool(verification_lines(state))
            state["notes"]=distinct(state["notes"],14)
            if state.get("local"):
                raise Changed()
            state["cursor"]=digest([stage,item["ticket"],state])
            cache.set(key,state,1800)
        finally:
            cache.delete(key+":busy")
    if pos>=2:
        # The public search can be cached. A previous reader's access is never cached with it.
        state["local"]=holdings(state,actor)
        state["notes"]=distinct(state["notes"],14)
    return {k:v for k,v in state.items() if k not in ("authority","candidates") and not k.startswith("_")}

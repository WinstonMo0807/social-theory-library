"""One public lookup, an optional evidence-bound suggestion and an explicit draft action."""
from datetime import timedelta
import hashlib
import re

from django.core.cache import cache
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from catalog import intelligent as ai
from catalog.models import Edition
from common.capabilities import Capability, has_capability
from ingestion.models import SourceRecord
from . import intelligent_entry_sources as src, intelligent_long_answer as prose
from .field_locks import state
from .intelligent_materials import queryset
from .intelligent_review import Changed, snapshot

BOOK = ("title","publisher","publication_year","authors","translators","isbn","version_label")
PERSON = ("birthYear","deathYear","originalName")


class Request(serializers.Serializer):
    action=serializers.ChoiceField(choices=["entry"])
    kind=serializers.ChoiceField(choices=["manual","catalog","scholar","subject"])
    term=serializers.CharField(min_length=2,max_length=60)
    stage=serializers.ChoiceField(choices=["find","compose","pick","discover","research","synthesize","deepen","revise","verify"])
    cursor=serializers.RegexField(r"^[0-9a-f]{64}$",required=False)
    edition=serializers.UUIDField(required=False)
    version=serializers.CharField(required=False,max_length=160)
    scholar=serializers.UUIDField(required=False)
    ticket=serializers.RegexField(r"^[0-9a-f]{64}$",required=False)
    field=serializers.ChoiceField(choices=[*BOOK,*PERSON,"abstract"],required=False)

    def validate(self,d):
        scholar=d["kind"]=="scholar"
        if (set(self.initial_data)-set(self.fields)
                or ("field" in d)!=(d["stage"]=="pick") or ("ticket" in d)!=(d["stage"]!="find")
                or ("cursor" in d)!=(d["stage"] in ("research","synthesize","deepen","revise","verify"))
                or ("scholar" in d and not scholar)
                or ("edition" in d)!=(d["kind"]=="catalog") or ("version" in d)!=("edition" in d)):
            raise ValidationError("请在当前书目或学者页重新核对。")
        from .intelligent_discovery_sources import term as public_term
        term=src.refs.clean_query("person" if scholar else "book",d["term"]).strip("《》 ")
        if not term:
            term=public_term(d["term"].strip("《》 "))
        isbn=src.number(term)
        if (not term or (not isbn and not public_term(term)) or (isbn and d["kind"]=="subject") or (not isbn and (not src.text(term,58) or not re.search(r"[^\W\d_]",term)))
                or (scholar and not re.fullmatch(r"[\u3400-\u9fff·]{2,12}|[^\W\d_][^\d_/:@]{1,57}",term))
                or (not scholar and not isbn and len(src.refs._key(term))<2)):
            raise ValidationError("只查可公开的姓名、题名或有效书号。")
        d["term"]=isbn or term
        return d


def digest(value):
    return hashlib.sha256(ai.pack(value)).hexdigest()


def context(data,actor):
    if data["kind"]=="catalog":
        try:
            edition,_,version=snapshot(data["edition"],data["version"])
        except Edition.DoesNotExist:
            raise Changed()
        return version,edition
    if data["kind"]=="scholar":
        sid=data.get("scholar")
        if not has_capability(actor,Capability.EDIT_DRAFT_AUTHORITY if sid else Capability.CREATE_AUTHORITY):
            raise PermissionDenied()
        if sid:
            profile=queryset("scholar",actor).filter(pk=sid).first()
            if not profile:
                raise Changed()
            return digest([str(sid),str(profile.updated_at),str(profile.person.updated_at)]),None
    return "",None


def choose(kind,term,official,other):
    book=kind=="book"
    candidates=official+other
    if not candidates:
        return None,"暂未找到可核对的资料，已保留当前填写。"
    if book:
        ids={r["isbn"] for r in candidates}
        if len(ids)!=1:
            return None,"同名书有多个版本。请对照版权页补上 ISBN。"
        names={src.refs._key(r["title"]) for r in candidates if re.search(r"[\u3400-\u9fff]",r["title"])}
        if len(names)>1 or len({r["douban"] for r in candidates if r.get("douban")})>1:
            return None,"同一书号对应的记录有分歧，请先核对版本。"
        if len({r["publication_year"] for r in candidates if r.get("publication_year")})>1:
            return None,"出版年份有分歧，请区分出版时间和印刷时间。"
        for name,label in (("authors","作者"),("translators","译者"),("publisher","出版社"),("version_label","版次")):
            values={re.sub(r"[/、，,]", "",src.refs._key(r[name])) for r in candidates
                    if r.get(name) and re.search(r"[\u3400-\u9fff]",r[name])}
            if len(values)>1:
                return None,label+"有分歧，请对照版权页核实。"
        best=next((r for r in candidates if re.search(r"[\u3400-\u9fff]",r["title"])),candidates[0])
        return best,"已核对 ISBN。" if src.number(term) else "找到一个同名版本，请以版权页为准。"
    if len(official)>1:
        return None,"多所高校有同名教师，请核对任职单位。"
    if official:
        return official[0],"已找到高校同名档案，请核对院系和研究方向。"
    unique=[r for r in other if r.get("identity")]
    if len(unique)==1:
        return unique[0],"查到同名人物，请核对年代和身份。"
    return None,"姓名还不足以确认身份，先核对院系或作品。"


def paired_summaries(left,right):
    # Match publisher sentences before generation. Never send unrelated praise from just one edition.
    def candidates(line):
        for sentence in re.split(r"(?<=[。！？])",line.removeprefix("内容提要：")):
            clean=src.refs._key(sentence)
            if len(clean)<14 or re.search(r"经典|深远|奠基|获奖|畅销|首创|[“”]",sentence):
                continue
            yield sentence,{clean[i:i+2] for i in range(len(clean)-1)}
    pairs=[]
    for a,x in candidates(left):
        for b,y in candidates(right):
            shared=len(x&y)
            if shared>=8 and shared/max(len(x),len(y))>=0.40:
                pairs.append((shared,a,b))
    if pairs:
        _,a,b=max(pairs)
        return ["内容提要："+a,"内容提要："+b]
    return []


def build(kind,term):
    official,other,notes=src.collect(kind,term)
    row,notice=choose(kind,term,official,other)
    fields={}
    lines=[]
    preview=False
    if kind=="book" and not row and not src.number(term) and len(official)>=2:
        # Only propose a work-level reading if two publisher editions have the same author and contents.
        first,second=official[:2]
        common=[line for line in first["evidence"] if line.startswith("目录节选：") and line in second["evidence"]]
        summaries=[next((line for line in r["evidence"] if line.startswith("内容提要：")),"") for r in (first,second)]
        if (first["isbn"]!=second["isbn"] and first.get("authors") and first["authors"]==second.get("authors")
                and first["title"]==second["title"] and common and all(summaries) and len(set(summaries))==2):
            paired=paired_summaries(*summaries)
            if paired:
                lines=["方向｜书介","问题｜为《"+first["title"]+"》比较两版共有的内容。","目标｜编目简介",
                       "依据｜"+first["title"]+" · 作者 "+first["authors"],
                       "依据｜版本甲 · "+paired[0],"依据｜版本乙 · "+paired[1]]
            if len(ai.pack({"task":"answer","lines":lines}))>2300 or any(not src.text(s[3:]) for s in lines[3:]):
                lines=[]
            preview=bool(lines)
    if row:
        if kind=="book":
            fields={k:row[k] for k in BOOK if row.get(k)}
            for k in ("authors","translators"):
                if k in fields:
                    fields[k]=[x.strip() for x in re.split(r"、| / ",fields[k]) if x.strip()]
            if not re.search(r"[\u3400-\u9fff]",row["title"]):
                # Romanized catalogue records are clues, not the Chinese title on the copyright page.
                fields={k:v for k,v in fields.items() if k in ("isbn","publication_year")}
        else:
            fields=row.get("identity",{})
        if (row in official or row.get("identity")) and row.get("evidence"):
            direction="书介" if kind=="book" else "人物"
            question="为《"+row["title"]+"》拟一段图书简介。" if kind=="book" else "为"+term+"拟一段学者简介。"
            lines=["方向｜"+direction,"问题｜"+question,"目标｜编目简介"]
            heading=row["title"]+" · "+row["source"]
            if kind=="book" and row.get("authors"):
                heading+=" · 作者 "+row["authors"]
            facts=[heading]+row["evidence"]
            for fact in facts:
                # Contents help match editions. Only the publisher synopsis supports a book description.
                if kind=="book" and not fact.startswith("内容提要：") and fact!=heading:
                    continue
                if src.text(fact) and len(ai.pack({"task":"answer","lines":lines+["依据｜"+fact]}))<=2300:
                    lines.append("依据｜"+fact)
            if len(lines)<5 or len("".join(lines[4:]))<24:
                lines=[]
    if row and row not in official and not official:
        other=[row]+[v for v in other if v!=row]
    return dict(row=row, notice=notice, fields=fields, lines=lines, preview=preview,
                sources=(official+other)[:12],notes=notes)


def checked_draft(response,lines):
    # Retain the whole visible response, even if it cannot be suggested as a field value.
    if not response or response["warnings"] or response["limited"]:
        return ""
    raw=response["text"]
    content=raw.partition("【核对】")[0].removeprefix("【简介】").strip()
    cites={int(i) for i in re.findall(r"\[(\d+)\]",content)}
    value=re.sub(r"\s*\[\d+\]","",content).strip()
    evidence=" ".join(lines[3:])
    cited=" ".join(lines[i+2] for i in cites if 0<i<=len(lines)-3)
    for line in lines[3:]:
        if re.search(r"研究领域|研究方向|研究及教学|目录节选|研究兴趣|从事",line):
            facts=re.split(r"[:：、，,。]",line)
            if any(len(word)>=3 and word in value and word not in cited for word in facts):
                return ""
        if "任教" in line and "教授" in value:
            years=re.findall(r"\d{4}",line)
            if not all(y in value for y in years):
                return ""
    if lines[0]=="方向｜人物" and (lines[3][3:].split(" · ")[0] not in value or
            any(job in value and job not in cited for job in ["教授","院长","博士","讲师","导师","研究员"])):
        return ""
    if "人物档案：" in evidence:
        years=re.findall(r"\d{4}",evidence)
        if (not {2,3}.issubset(cites) or re.findall(r"\d{4}",value)!=years or
                re.search(r"(未提供|未提及|缺少|无法|不详|未给出).{0,14}(生卒|出生|去世|逝世)",raw)):
            return ""
    if "版本甲 · " in evidence and (not {2,3}.issubset(cites) or re.search(
            r"出版|版本|印次|ISBN|\d{4}|经典|深远|深刻影响|核心概念|提出了|[“”]|……",value)):
        return ""
    if "目录节选" in lines[-1] and sum(1 for s in re.split("、",lines[-1].split("：")[-1]) if s in value)>2:
        return ""
    if any(y not in cited for y in re.findall(r"\d{4}",value)):
        return ""
    if lines[0]=="方向｜书介" and ("《"+lines[3].split(" · ")[0][3:]+"》") not in value:
        return ""
    if (not any(2<=i<=len(lines)-3 for i in cites) or not 20<=len(value)<=225
            or not src.text(value) or re.search(r"[\[\]【】]|无法|资料不足|建议核对|信息不足|^简介[：:]|首创|奠基人|享誉|权威|现任|至今",value)
            or any(t.strip("《》") not in evidence for t in re.findall(r"《[^》]+》|\d{2,4}",value))
            or any(value[i:i+28] in evidence for i in range(len(value)-27))):
        return ""
    return value


def signed(actor,item,field,value):
    from catalog.manual_catalog_candidates import signed_prefill
    row=item["row"]
    editorial=field=="abstract"
    origin=row["source"]+(" · STL Intelligent 建议" if editorial else "")
    # Only create a source record after an explicit decision. No whole page, prompt or contact details.
    record=SourceRecord.objects.create(provider="stl:intelligent_entry",operation="prefill",
        external_id=row["isbn"], request_fingerprint=digest([row["url"],field,value]),
        raw_response=dict(url=row["url"],isbn=row["isbn"],field=field,value=value,generated=editorial),
        expires_at=timezone.now()+timedelta(days=1),status="succeeded")
    return signed_prefill(dict(id=str(record.pk),source="stl:intelligent_entry",source_label=origin,
        source_url=row["url"],version_note="ISBN "+row["isbn"],fields={field:value},
        evidence=[dict(source_record_id=str(record.pk),category=origin,summary="编辑确认后填入草稿",
                       locator={"url":row["url"]})]),actor.pk)


def entry(payload,actor):
    form=Request(data=payload)
    form.is_valid(raise_exception=True)
    data=form.validated_data
    from .intelligent_capture import accepted
    accepted(actor, data)
    stamp,edition=context(data,actor)
    kind,term,stage=data["kind"],data["term"],data["stage"]
    tag=digest(["entry-2",str(actor.pk),actor.token_version,kind,term,stamp])
    name="stli:entry:"+tag
    item=cache.get(name)
    if item:
        records=[r for r in item["sources"] if r["source"].endswith(" · 站内查证记录")]
        if records:
            who="baidu" if kind=="scholar" else "douban"
            if records!=list(src.from_catalog(who,term,src.number(term))):
                cache.delete(name)
                item=None
    if stage=="find" and not item:
        from .intelligent_access import permitted
        if not permitted(actor):
            return {"notice":"最近查询较多，请稍后再试。","edition":str(data.get("edition") or "")}
        if not cache.add(name+":working",1,45):
            return {"notice":"正在核对同一条资料。","edition":str(data.get("edition") or "")}
        try:
            if kind=="subject":
                item=dict(row=None,fields={},lines=[],preview=False,sources=[],notes=[],notice="")
            else:
                item=build("person" if kind=="scholar" else "book",term)
            item["ticket"]=digest([tag,item])
            cache.set(name,item,1800 if item["sources"] else 300)
        finally:
            cache.delete(name+":working")
    if not item or (stage!="find" and data["ticket"]!=item["ticket"]):
        raise Changed()
    fields=dict(item["fields"])
    lines=item["lines"]
    response=None
    notes=list(item["notes"])
    if any(s["source"] in ("Wikidata","Open Library") and not src.research_source_enabled(
            "wikidata" if s["source"]=="Wikidata" else "openlibrary") for s in item["sources"]):
        cache.delete(name)
        raise Changed()
    if stage in ("discover","research","synthesize","deepen","revise","verify"):
        from .intelligent_discovery import discover
        result=discover(data,item,actor)
        if context(data,actor)[0]!=stamp or cache.get(name,{}).get("ticket")!=item["ticket"]:
            raise Changed()
        return {**result,"edition":str(data.get("edition") or "")}
    result={k:item[k] for k in ("sources","notice","ticket")}
    result["materials"]=[s[3:] for s in lines[3:]]
    result["preview_only"]=item["preview"]
    if stage=="compose" or data.get("field")=="abstract":
        if not lines:
            raise Changed()
        response=prose.generate(lines,actor,item["ticket"],notes,review=stage=="pick")
        if response:
            draft=checked_draft(response,lines)
            result["raw"]=response["text"]
            notes.extend(response["warnings"])
            if draft and item["preview"]:
                result["preview"]=draft
            elif draft:
                fields["abstract"]=draft
            elif not notes:
                notes.append("简介与材料还需逐项核对，保留原答供参考。")
    if context(data,actor)[0]!=stamp:
        raise Changed()
    if stage=="pick":
        field=data["field"]
        if field not in fields:
            raise Changed()
        if edition:
            locked=edition.field_decisions.filter(field_name=field,status__in=["confirmed","conflict","not_applicable"]).exists()
            if locked or field!="abstract" or not any(f["name"]==field and f["can_edit"] and not f["locks"]
                    and f["value"] in ("",None) for f in state(edition,actor)):
                raise Changed()
        if kind=="manual":
            result["manual"]=signed(actor,item,field,fields[field])
    result.update(fields=fields,can_compose=bool(lines),notes=notes)
    return {**result,"edition":str(data.get("edition") or "")}

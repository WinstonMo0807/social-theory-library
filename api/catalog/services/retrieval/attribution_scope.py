"""Bind a possible speech act to its own words. No author fallback or implied endorsement."""
import re
from collections import Counter

from ..academic_reading import digest, ensure
from ..academic_links import ResearchLinks
from . import reported_passages as reports, continuous_notes as notes, report_introduction as intro
from . import argument_transitions as transitions
from .report_wiki import ambiguous_forms, spelling_key

VERSION = "voice-scope-1"
# Look for a verb first. A name by itself or a cited book is never a speaking turn.
PREDICATE = re.compile(
    r"(?P<reply>反驳|反駁|质疑|質疑|反对|反對|赞同|贊同|同意|批评|批評|回应|回應|"
    r"\b(?:disagrees?|rejects?|criti[cs]i[sz]es?|agrees?|objects?|responds?)\b)|"
    r"(?P<report>提出(?!了?问题)|强调|強調|表示|辩称|聲稱|声称|答复|補充|补充|"
    r"告诉|告訴|主張|说过|說過|" + reports.ZH + r"|" + reports.EN + r"|\b(?:told|maintains?|observes?|notes?)\b)",
    re.I)
LIMIT = re.compile(r"[，,；;！？!?。]|(?<!\w)\.(?=\s|$)")
SWITCH = re.compile(r"[\s，,；;]*(?:但(?:是)?|然而|相反|不过|可是|而我|而他|而她|而本文|"
                    r"(?:but|yet|however)\b)",re.I)
NEGATIVE = re.compile(r"(?:从来没有|从未|从不|不曾|并未|并不|并没有|没有|未曾|不是|并非|不能|"
                      r"不|未|沒|没|無|\b(?:does not|did not|never|cannot|not))\s*$",re.I)
MODAL = re.compile(r"(?:明确地?|进一步|接着|却|也曾|曾经|曾|则|还|也|又|这样|所|曾经明确|再次|"
                   r"\b(?:also|then|once|instead|explicitly))\s*$", re.I)
INTRO = re.compile(r"^(?:(?:但是|然而|可是|因此|此外|正如|例如|相反|不过|后来|而|但|据|如)|"
                   r"(?:but|however|yet|as)\b)\s*",re.I)
TITLE = re.compile(r"(?:博士|教授|先生|女士|研究员|院士)$")
PREFIX = re.compile(r"(?:社会学家|人类学家|经济学家|历史学家|研究者|学者|教授|博士|"
                    r"调查员|受访者|被访者|访谈对象|调查对象|受訪者|譯者|译者|编者|編者|"
                    r"(?:Professor|Dr\.?|Prof\.?|interviewee|respondent)\s+)",re.I)
PRONOUN = re.compile(r"(?:我们|我|本人|本文|本章|本书|本研究|笔者|作者|他|她|他们|她们|有人|"
                     r"该作者|该学者|受访人|访员|译注|编注|译者注|編者註|"
                     r"(?:i|we|he|she|they|the author|the respondent|the interviewer|the translator))",re.I)
POSSIBLE = re.compile(r"[\u3400-\u9fff·]{2,9}|[A-Z][a-zA-Z'-]{1,28}(?: [A-Z][a-zA-Z'-]{1,24}){0,3}")
RECIPIENT = re.compile(r"(?P<actor>.+?)(?:对|對|向|跟)(?P<hearer>[^，。：,;；:]{1,18})$")
DANGER = {"entered","ambiguous","nested","leaves","unmatched_open","unmatched_close","open_right",
          "image_gap","structure_review","quoted_before","quote_continues","mixed_closers"}
NAME = {"lexicon","named"}
CATEGORIES = {"all","name","role","reply","quoted","check"}


class Forms:
    """STL verified spellings identify a string, never an identity in this passage."""
    def __init__(self,index):
        self.lexicon = index.fingerprint
        self.people = {spelling_key(e["term"]) for e in index.entries.values() if e["kind"]=="person"}
        self.ambiguous = ambiguous_forms(index.entries)


def trim(text,a,b,chars=" \t\r\n"):
    while a<b and text[a] in chars:
        a+=1
    while b>a and text[b-1] in chars:
        b-=1
    return a,b


def subject(text,a,b,forms,spans):
    a,b = trim(text,a,b)
    lead = INTRO.match(text[a:b])
    if lead and len(lead[0])<b-a:
        a+=lead.end()
    a,b = trim(text,a,b)
    recipient = RECIPIENT.fullmatch(text[a:b])
    if recipient:
        spans["recipient"]=[a+recipient.start("hearer"),a+recipient.end("hearer")]
        b=a+recipient.end("actor")
        a,b=trim(text,a,b)
    if a>=b:
        return "missing"
    word = text[a:b]
    if PRONOUN.fullmatch(word) or PREFIX.fullmatch(word) or reports.ACTOR.fullmatch(word):
        spans["actor"]=[a,b]
        return "role"
    lead = PREFIX.match(word)
    tail = TITLE.search(word)
    if lead:
        spans["title"]=[a,a+lead.end()]
        a+=lead.end()
    if tail and b-len(tail[0])>a:
        spans["honorific"]=[b-len(tail[0]),b]
        b-=len(tail[0])
    a,b=trim(text,a,b)
    if b<=a:
        return "missing"
    candidate = text[a:b]
    spelling = spelling_key(candidate)
    if spelling in forms.people:
        spans["actor"]=[a,b]
        return "ambiguous" if spelling in forms.ambiguous else "lexicon"
    if (not POSSIBLE.fullmatch(candidate) or intro.UNSAFE.search(candidate)
            or re.search(r"或|和|等|及|、|一位|某位|那位|这位|一名|几位|多位|们|自己|该文|诸|群众",candidate)):
        return "missing"
    spans["actor"]=[a,b]
    # Even after an occupational title, this is only a possible personal name.
    if ((lead or tail) and (2<=len(candidate)<=4 or "·" in candidate or candidate.isascii())
            and not PRONOUN.fullmatch(candidate)):
        return "named"
    return "subject"


def predicates(text):
    for m in PREDICATE.finditer(text):
        a,b=m.span()
        if m[0] in ("说","說","问") and ((a and text[a-1] in "假学傳传解论小讨詢疑")
                or not re.match(r"\s*[:：,，”“「『]",text[b:])):
            continue
        yield m


def turns(text,forms,flags=()):
    """One evidence record per speech predicate. Keep denied acts and uncertain boundaries separate."""
    matches = list(predicates(text))
    if not matches:
        return []
    result = []
    cuts = list(LIMIT.finditer(text))
    for i,m in enumerate(matches):
        a,b = m.span()
        verb=m[0].casefold()
        boundary=max((c.end() for c in cuts if c.end()<=a),default=0)
        issues=set(flags)&DANGER
        if i and matches[i-1].end()>boundary:
            issues.add("embedded")
        if i+1<len(matches) and not any(b<=c.start()<matches[i+1].start() for c in cuts):
            issues.add("embedded")
        spans={"verb":[a,b]}
        left=a
        # The polarity of the reporting predicate differs from a negative word in its content.
        for _ in range(3):
            denied=NEGATIVE.search(text[boundary:left])
            adverb=MODAL.search(text[boundary:left])
            if denied:
                spans["denial"]=[boundary+denied.start(),boundary+denied.end()]
                left=boundary+denied.start()
                issues.add("denied")
            elif adverb:
                left=boundary+adverb.start()
            else:
                break
        if verb=="告诉我":
            spans["verb"]=[a,a+2]
            spans["recipient"]=[a+2,b]
        elif verb=="told me":
            spans["verb"]=[a,a+4]
            spans["recipient"]=[b-2,b]
        kind=subject(text,boundary,left,forms,spans)
        if verb in {"明确指出","曾经指出"}:
            spans["verb"]=[b-2,b]
        start,_=trim(text,b,len(text)," \t\r\n：:，,")
        if verb in ("告诉","告訴","told"):
            receiver=re.match(r"([^，,：:；;。!?？!]{1,25})\s*[，,：:]",text[start:])
            if receiver:
                spans["recipient"]=[start,start+receiver.end(1)]
                start,_=trim(text,start+receiver.end(),len(text))
            else:
                issues.add("unclear_recipient")
        mode="reply" if m["reply"] else "reported"
        if any(
                text[:a].count(k)!=text[:a].count(v) if k!=v else text[:a].count(k)%2
                for k,v in reports.marks.QUOTE.items()):
            issues.add("inside_quote")
        if start<len(text) and text[start] in reports.marks.QUOTE:
            end=text.find(reports.marks.QUOTE[text[start]],start+1)
            if end==-1:
                issues.add("open_quote")
                end=len(text)
            else:
                end+=1
            if mode!="reply":
                mode="quoted"
            if any(start<=other.start()<end for other in matches[i+1:]):
                issues.add("embedded")
            if end<len(text) and text[end] not in " ，,。；;.!?！？\r\n":
                issues.add("unclear_end")
        else:
            # Never absorb a later response or another person's sentence.
            end=len(text)
            limit=matches[i+1].start() if i+1<len(matches) else len(text)
            for c in cuts:
                if c.start()<start:
                    continue
                if (text[c.start()] not in "，," or SWITCH.match(text,c.start())
                        or c.start()<limit<len(text)):
                    end=c.start()
                    break
            if limit<end:
                issues.add("embedded")
                end=limit
        start,end=trim(text,start,end," \t\r\n，,。！？!?;；.")
        if start>=end or not any(c.isalpha() for c in text[start:end]):
            continue
        spans["words"]=[start,end]
        for index,x,y in reports.cues.signals(text[start:end],start):
            name=reports.cues.ROLES[index]
            if name in {"negation","condition","objection","revision"} and x<y:
                spans[name]=[x,y]
        if text[boundary:a].strip().startswith(("如果","假设","假如","倘若")):
            issues.add("hypothetical")
        if kind in {"ambiguous","missing","subject"}:
            issues.add(kind)
        if mode=="reply" and i==0:
            issues.add("outside_response")
        result.append(dict(mode=mode,kind=kind,spans=spans,issues=sorted(issues),guards=sorted(set(flags)&DANGER)))
    return result


def categories(turn):
    out={"all"}
    if turn["issues"]:
        out.add("check")
    elif turn["kind"] in NAME:
        out.add("name")
    elif turn["kind"]=="role":
        out.add("role")
    if turn["mode"] in {"reply","quoted"}:
        out.add(turn["mode"])
    return sorted(out)


def covering(frames,x,y):
    """Do not assign a whole sentence's actor to a clause outside the reported words."""
    ensure(0<=x<y,"clip")
    return [v for v in frames if v["spans"]["words"][0]<=x<y<=v["spans"]["words"][1]]


def proposed_name(text,frames,x,y):
    matched=covering(frames,x,y)
    if len(matched)!=1 or "name" not in categories(matched[0]):
        return ""
    a,b=matched[0]["spans"]["actor"]
    return text[a:b]


def protocol():
    return [VERSION,transitions.rq.VERSION,reports.VERSION,reports.marks.VERSION,reports.cues.PROTOCOL]


def record_id(book,ref,turn):
    return digest([VERSION,book.snapshot,ref["id"],turn])


def build(book,plan,atlas,queue,forms,check):
    rows,counts=[],Counter()
    for idx,lines in transitions.locate(book,plan,atlas,queue,check):
        audit=reports.marks.audit(book,plan,atlas["runs"][idx],check)
        states=reports.line_scopes(lines,audit)
        for j,(line,flags) in enumerate(zip(lines,states,strict=True)):
            if not j%32:
                check()
            counts["sentences"]+=1
            ref=line.proof
            text="".join(book.verify(ref))
            found=turns(text,forms,flags)
            if not found:
                continue
            counts.update(with_predicate=1,several=int(len(found)>1))
            coords=[[s["page_number"],s["start"],s["end"]] for s in ref["segments"]]
            items=[]
            for turn in found:
                counts.update(categories(turn))
                counts["kind_"+turn["kind"]]+=1
                counts.update(cross=int(len(coords)>1),denied=int("denial" in turn["spans"]),
                              recipient=int("recipient" in turn["spans"]))
                items.append(record_id(book,ref,turn))
            rows.append([idx,j,coords,ref["id"],sorted(set(flags)&DANGER),items])
    ensure(counts["sentences"]==queue["counts"]["lines"],"partial")
    return dict(version=protocol(),snapshot=book.snapshot,lexicon=forms.lexicon,
                atlas=digest(atlas),counts=dict(counts),rows=rows)


def check_table(book,atlas,table,forms):
    ensure(table["version"]==protocol() and table["snapshot"]==book.snapshot==atlas["snapshot"]
           and table["atlas"]==digest(atlas) and table["lexicon"]==forms.lexicon and
           book.source["edition"]==atlas["edition"],"scope_changed")


def materialize(book,atlas,record,forms):
    r,j,coords,uid,flags,items=record
    ensure(type(r) is int and 0<=r<len(atlas["runs"]) and type(j) is int and j>=0,"index")
    run=atlas["runs"][r]
    ref=book.evidence(coords)
    ensure(book.snapshot==atlas["snapshot"] and ref["id"]==uid and
           tuple(run["start"])<=tuple(coords[0][:2])<(coords[-1][0],coords[-1][2])<=tuple(run["end"]),
           "wrong_scope")
    for (p,_,a),(q,b,_) in zip(coords,coords[1:]):
        ensure(q==p+1 and a==len(book.pages[p-1].text) and b==0,"gap")
    found=turns("".join(book.verify(ref)),forms,flags)
    ensure(items and items==[record_id(book,ref,t) for t in found],"changed_turn")
    return ref,found


def parts(book,ref,turn):
    return {k:notes.narrow(book,ref,a,b) for k,(a,b) in turn["spans"].items()}


def clip_relation(book,parent,clip,turn):
    """Distinguish the selected words, the reporting clause and the surrounding sentence."""
    book.verify(clip)
    point=clip["segments"][0]
    left=intro.offset(parent,(point["page_number"],point["start"]))
    right=left+sum(s["end"]-s["start"] for s in clip["segments"])
    ensure(notes.narrow(book,parent,left,right)==clip,"wrong_clip")
    a,b=turn["spans"]["words"]
    if right<=a or b<=left:
        return "elsewhere"
    if a<=left and right<=b:
        return "inside"
    if left<=a and b<=right:
        return "includes"
    return "partial"


def selected(book,atlas,table,forms,check,category="all",actor="",query=""):
    """Both filters must match one speech act. Neither filter sees titles or other turns."""
    ensure(category in CATEGORIES,"bad_category")
    check_table(book,atlas,table,forms)
    for j,record in enumerate(table["rows"]):
        if not j%32:
            check()
        ref,frames=materialize(book,atlas,record,forms)
        text="".join(book.verify(ref))
        for frame in frames:
            if category not in categories(frame):
                continue
            spans=frame["spans"]
            if actor and ("actor" not in spans or actor!=text[slice(*spans["actor"])]):
                continue
            if query and query not in text[slice(*spans["words"])]:
                continue
            yield ref,frame


def graph(book,rows,forms,withdrawn=()):
    """Wiki review blocks for the visible scope only. Speech locations never imply attribution."""
    nodes,valid,off=[],set(),set(withdrawn)
    hidden=any(book.source.get(k) in off for k in ("scope","rev","revision","work","edition","asset"))
    for ref,turn in rows:
        ensure(turn in turns("".join(book.verify(ref)),forms,turn["guards"]),"unbound_turn")
        fields=parts(book,ref,turn)
        refs={r["id"]:r for r in (ref,*fields.values())}
        allowed=[k for k,v in refs.items() if not hidden and all(s["page_id"] not in off for s in v["segments"])]
        valid.update(allowed)
        uid=record_id(book,ref,turn)
        metadata=dict(edition=ref["edition"],speaker_verified=False,publication_eligible=False,
                      retrieval_eligible=False,approval="unreviewed")
        nodes.append(dict(metadata,id=uid,kind="speech_location",state="machine_candidate",refs=list(refs),
                          mode=turn["mode"],source=ref["id"],parents=[],issues=turn["issues"],
                          parts={k:v["id"] for k,v in fields.items()}))
        nodes.append(dict(metadata,id=digest([VERSION,"block",uid]),kind="wiki_block",
                          state="machine_draft",parents=[uid],refs=[ref["id"]]))
    return ResearchLinks(nodes,valid,withdrawn=off)

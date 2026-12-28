"""Literal grammatical ranges in the signed source. No stance, speaker or equivalence inferred."""
from bisect import bisect_left
from collections import Counter
import re

from ..academic_reading import digest,ensure
from . import attribution_scope as speech

VERSION="argument-ranges-1"
LABELS=dict(condition="成立条件",restriction="范围措辞",exception="例外或排除",
            distinction="否定与另说",inference="推论受限",revision="修正用语")
FIELDS=dict(mark="原字",left="前半句",right="后半句",link="承接词",extent="相关分句")
# Each part remains a separate text span. Do not infer sufficiency from necessity
# or merge a denial of the speech act with negation inside its content.
CLIP=r"[^，,。！？!?；;：:\n]"
RULES=[
    ("condition",rf"(?P<mark>只有|唯有|惟有|仅当|僅當|除非)(?P<left>{CLIP}{{1,110}})[，,]\s*"
                 rf"(?P<right>{CLIP}{{0,35}}?(?P<link>才能|才会|才會|才|否则|否則|不然){CLIP}{{1,120}})"),
    ("exception",rf"(?P<mark>除了|除去|除开|除)(?P<left>{CLIP}{{1,72}}?)(?P<link>以外|之外|外)(?=[，,。；;！？])"),
    ("distinction",rf"(?P<mark>并不是|並不是|并非|並非|不是)(?P<left>{CLIP}{{1,110}})[，,]\s*"
                   rf"(?P<link>而是|却是|卻是|而在于|而在於)(?P<right>{CLIP}{{1,120}})"),
    ("distinction",r"(?P<mark>\bnot\b)(?!\s+(?:only|just|merely)\b)\s+(?P<left>[^,;.!?\n]{1,140}?)"
                   r",?\s+(?P<link>but(?:\s+rather)?)\s+(?P<right>[^,;.!?\n]{1,140})"),
    ("restriction",r"(?P<mark>仅限于|僅限於|只限于|只限於|只适用于|只適用於|仅适用于|僅適用於|"
                   r"仅在|僅在|局限于|局限於|仅就|就此而言|限于|限於|限定在|"
                   r"\b(?:only\s+(?:if|when|where|in)|appl(?:y|ies)\s+only\s+to|restricted\s+to|limited\s+to)\b)"),
    ("exception",r"(?P<mark>例外是|例外情况|例外情形|但有例外|除外|不包括|不包含|"
                 r"\b(?:except(?:\s+for|\s+when|\s+where)?|excluding|unless|with\s+the\s+exception\s+of)\b)"),
    ("inference",r"(?P<mark>(?:并|並)?(?:不能|不应|不應|不可)(?:由此|因此|据此|據此|从中|從中)?"
                 r"(?:推断|推斷|推导|推導|断定|斷定|推出|证明|證明|说明|說明|认为|認為)|"
                 r"(?:并|並)?不(?:必然|一定)?(?:意味着|意味著|等于|等於|代表)|"
                 r"\b(?:(?:does|do|did)\s+not\s+(?:necessarily\s+)?(?:mean|imply|follow|prove)|cannot\s+(?:infer|conclude))\b)"),
    ("revision",r"(?P<mark>(?:我|我们|筆者|笔者|作者)(?:在这里|在此|现在|現已|现已|后来|不得不|必须|应该|要|曾经|将)?"
                r"(?:修正|改正|撤回|收回|放弃|放棄|改變了看法|改变了看法)|"
                r"\b(?:we|i)\s+(?:now\s+|have\s+)?(?:revise|withdraw|retract|abandon)(?:d|ed)?\b)"),
]
COMPILED=tuple((k,re.compile(s,re.I)) for k,s in RULES)
CUT=re.compile(r"[，,。！？!?；;：:\n]|(?<!\w)\.(?:\s|$)|\.(?=\s+[A-Z]|$)")
NEGATED=re.compile(r"(?:不|并不|并非|並非|不是|未|没有|沒有|并没有|\b(?:not|never))\s*$",re.I)
ANAPHORA=re.compile(r"^\s*(?:然而|但是|但|不过|可是|因此|这(?:一|个|样|种|里|些)|上述|前述|由此|其余|"
                    r"that\s+|this\s+|however\b|these\s+|it\s+does\b)",re.I)


def parse(text):
    """Only recognize what is actually printed. Keep unresolved boundaries as review flags."""
    out=[]
    boundaries=[m.start() for m in CUT.finditer(text)]
    for family,pattern in COMPILED:
        for m in pattern.finditer(text):
            a,b=m.span()
            fields={k:list(m.span(k)) for k,v in m.groupdict().items() if v is not None}
            issues=[]
            if NEGATED.search(text[max(0,a-15):a]):
                issues.append("prior_negation")
            if "left" not in fields:
                x=bisect_left(boundaries,a)
                lo=boundaries[x-1]+1 if x else 0
                hi=boundaries[x] if x<len(boundaries) else len(text)
                if not lo<=a<b<=hi:
                    continue
                if hi==len(text) and not text.endswith(("”","’","」","』")):
                    issues.append("open_end")
                if lo==a and b==hi:
                    issues.append("no_complement")
                fields["extent"]=[lo,hi]
            else:
                if b<len(text) and not CUT.match(text,b) and text[b] not in "”’」』.":
                    issues.append("check_end")
            out.append(dict(kind=family,fields=fields,issues=issues))
    return sorted(out,key=lambda v:(v["fields"]["mark"][0],v["kind"]))


def frame(book,parent,description,guards=()):
    text="".join(book.verify(parent))
    ensure(description in parse(text),"marker_changed")
    parts={k:speech.notes.narrow(book,parent,a,b) for k,(a,b) in description["fields"].items()}
    evidence=list(dict.fromkeys([parent["id"],*(v["id"] for v in parts.values())]))
    flags=sorted(set(description["issues"])|set(guards))
    node=dict(protocol=VERSION,kind="source_wording",edition=parent["edition"],family=description["kind"],
              parent=parent["id"],refs=evidence,parts={k:v["id"] for k,v in parts.items()},flags=flags,
              state="machine_candidate",meaning="unverified",speaker_verified=False,
              retrieval_eligible=False,publication_eligible=False,approval="unreviewed")
    return dict(node,id=digest(node)),parts


def build(book,plan,atlas,queue,voices,forms,check):
    """Store only sparse locations. Speech evidence is a pointer into the existing voice table."""
    speech.check_table(book,atlas,voices,forms)
    by_pos={(row[0],row[1]):i for i,row in enumerate(voices["rows"])}
    ensure(len(by_pos)==len(voices["rows"]),"duplicate_voice")
    counts=Counter()
    data=[]
    for r,rows in speech.transitions.locate(book,plan,atlas,queue,check):
        for j,row in enumerate(rows):
            if j%64==0:
                check()
            counts.update(sentences=1)
            ref=row.proof
            x=by_pos.pop((r,j),None)
            text="".join(book.verify(ref))
            descriptions=parse(text)
            if x is None and not descriptions:
                continue
            if x is not None:
                ensure(voices["rows"][x][3]==ref["id"],"changed_speaker")
            tags=[d["kind"] for d in descriptions]
            flags=sorted(set(row.flags)&speech.DANGER)
            ids=[frame(book,ref,d,flags)[0]["id"] for d in descriptions]
            ranges=[[p["page_number"],p["start"],p["end"]] for p in ref["segments"]]
            data.append([r,j,row.stream,ranges,ref["id"],flags,tags,ids,x])
            counts.update(tags)
            counts.update(indexed=1,wording=int(bool(tags)),frames=len(tags),voice=int(x is not None),
                          both=int(x is not None and bool(tags)),cross=int(bool(tags) and len(ranges)>1))
    ensure(not by_pos and counts["sentences"]==queue["counts"]["lines"],"incomplete")
    return dict(version=VERSION,snapshot=book.snapshot,atlas=digest(atlas),voice_table=digest(voices),
                counts=dict(counts),rows=data)


def verify(book,atlas,voices,forms,table):
    speech.check_table(book,atlas,voices,forms)
    ensure(table["snapshot"]==book.snapshot and table["version"]==VERSION and
           table["atlas"]==voices["atlas"] and table["voice_table"]==digest(voices)
           and table["counts"].get("indexed",0)==len(table["rows"]),"wrong_table")


def resolve(book,atlas,voices,forms,row):
    r,j,stream,ranges,uid,guards,tags,expected,voice=row
    ensure(type(r) is int and 0<=r<len(atlas["runs"]) and type(j) is int and j>=0 and
           type(stream) is int and stream>=0,"invalid_location")
    run=atlas["runs"][r]
    ref=book.evidence(ranges)
    ensure(ref["id"]==uid and tuple(run["start"])<=tuple(ranges[0][:2])
           and (ranges[-1][0],ranges[-1][2])<=tuple(run["end"]),"outside")
    text="".join(book.verify(ref))
    descriptions=parse(text)
    frames=[frame(book,ref,d,guards) for d in descriptions]
    ensure(tags==[d["kind"] for d in descriptions] and [a["id"] for a,_ in frames]==expected,
           "changed_wording")
    turns=[]
    if voice is not None:
        ensure(type(voice) is int and 0<=voice<len(voices["rows"]),"invalid_speaker")
        saved=voices["rows"][voice]
        ensure(saved[:2]==[r,j] and saved[3]==ref["id"],"disjoint")
        parent,found=speech.materialize(book,atlas,saved,forms)
        ensure(parent==ref,"changed_parent")
        turns=[(v,speech.parts(book,ref,v)) for v in found]
    return ref,frames,turns

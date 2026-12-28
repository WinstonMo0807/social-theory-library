"""Independent textual checks. Preserve the model's reading, including contradictions."""
import re

from ..academic_reading import digest, ensure
from ..claims import stance
from ..intelligence_claim_voice import mentions


# A nearby name alone never binds a report. Require a contiguous speech construction.
VERB = re.compile(r"[ \t]*(?:也|曾经|曾|则|还|明确|又|进一步|在此)?[ \t]*"
                  r"(认为|認為|主张|指出|写道|提出|强调|说过|说道|说(?!明|服|法|理)|告诉我|回答|回忆道|"
                  r"argues?|contends?|writes?|reports?|states?|says?|said|told me)(?![A-Za-z])", re.I)
FIRST = re.compile(r"(?:^|[。；，、：,;]\s*)(?P<self>我们|本文|本书|本章|我|\bwe|\bi)"
                   r"\s*(?P<verb>认为|指出|主张|将证明|强调|提出|argue\b|claim\b|show\b|contend\b)", re.I)
EDITOR = re.compile(r"^\s*[\[【（(]?\s*(译者注|译注|譯者註|編者註|编者注|编注|"
                    r"translator['’]s note|editor['’]s note)\s*[:：]", re.I)
ROLE = re.compile(r"(受访者|被访者|受訪者|访谈对象|调查对象|学者|教授|研究者|译者|编者)\s*$")
QUOTE = {"“":"”","‘":"’","「":"」","『":"』",'"':'"'}
RESPONSE = re.compile(r"[，,；;]\s*(?:但是|但|而)?(?:我们|我|本文|本书)\s*(?:明确|完全|并不|并非|不)?"
                      r"(?:赞同|同意|反对|不赞成|批评|质疑|反驳)")


def _head(text, start, name, end, verb_start, verb_end, *, role="", first=False):
    pos = verb_end
    while pos < len(text) and text[pos] in " \t，,:：":
        pos += 1
    if pos >= len(text) or not any(t.isalpha() for t in text[pos:]):
        return None
    close = QUOTE.get(text[pos])
    response = None
    if close:
        stop = text.find(close, pos+1)
        if stop <= pos+1 or text[pos] in text[pos+1:stop] or (stop+1<len(text) and
                text[stop+1] not in "，。！？,；;.!? \t\n"):
            return None
        if "：" not in text[verb_end:pos] and ":" not in text[verb_end:pos]:
            return None
        last = stop+1
        mode = "引语"
        response = RESPONSE.match(text, last)
    else:
        response = RESPONSE.search(text, pos)
        last = response.start() if response else len(text)
        mode = "自述" if first else "转述"
    if not text[pos:last].strip():
        return None
    spans = {"speaker":[start,end], "reporting":[verb_start,verb_end], "proposition":[pos,last]}
    if response:
        spans["reaction"] = list(response.span())
    fragment = text[pos:last]
    for pattern in (stance._ZH_NEGATION_RE,stance._EN_NEGATION_RE):
        marker = pattern.search(fragment)
        if marker:
            spans["negative"] = [pos+marker.start(), pos+marker.end()]
            break
    return dict(speaker=name, mode=mode, voice=role, spans=spans)


def frames(text, names):
    """Only explicit speaker constructions. Nested readings stay separate and unresolved."""
    rows=[]
    note=EDITOR.match(text)
    if note:
        role="译者" if note[1].startswith(("译","譯","trans","Trans")) else "编者"
        rows.append(_head(text,note.start(1),note[1],note.end(1),note.end(1),note.end(),role=role,first=True))
    for match in FIRST.finditer(text):
        lead=text[:match.start("self")]
        if any(lead.count(l)!=lead.count(r) if l!=r else lead.count(l)%2 for l,r in QUOTE.items()):
            continue
        rows.append(_head(text,match.start("self"),match["self"],match.end("self"),
                          match.start("verb"),match.end("verb"),role="作者",first=True))
    for name in dict.fromkeys(names):
        if not name or not mentions(name,text):
            continue
        for match in re.finditer(re.escape(name),text):
            if name[0].isascii() and match.start() and text[match.start()-1].isascii() and text[match.start()-1].isalnum():
                continue
            verb=VERB.match(text,match.end())
            if not verb:
                continue
            role=ROLE.search(text[:match.start()])
            voice=""
            if role:
                voice=("被引学者" if role[1] in ("学者","教授","研究者") else
                       role[1] if role[1] in ("译者","编者") else "受访者")
            rows.append(_head(text,match.start(),name,match.end(),verb.start(1),verb.end(1),role=voice))
    return sorted((r for r in rows if r),key=lambda r:r["spans"]["speaker"])


def inspect(book, proof, people, *, draft=None):
    text,=book.verify(proof)
    parent,=proof["segments"]
    results=[]
    candidates=frames(text,people)
    for candidate in candidates:
        refs={}
        for label,(start,end) in candidate["spans"].items():
            ensure(0 <= start < end <= len(text),"invalid_speech_range")
            ref=book.evidence([(parent["page_number"],parent["start"]+start,parent["start"]+end)])
            ensure(book.verify(ref)==[text[start:end]],"speech_range_changed")
            refs[label]=ref
        flags=[]
        if len(candidates)>1:
            flags.append("multiple_frames")
        if draft:
            if draft["mode"]!=candidate["mode"]:
                flags.append("mode_conflict")
            if candidate["voice"] and draft["voice"]!=candidate["voice"]:
                flags.append("voice_conflict")
            if candidate["speaker"] in people and draft["speaker"]!=candidate["speaker"]:
                flags.append("name_conflict")
            if "negative" in refs and draft["polarity"]=="肯定":
                flags.append("negative_marker")
        key=digest(["speech-loci-1",proof["id"],{k:v["id"] for k,v in refs.items()}])
        results.append(dict(id=key,source=proof["id"],evidence=refs,voice_hint=candidate["voice"],
                            mode_hint=candidate["mode"],flags=flags,state="unreviewed"))
    return results

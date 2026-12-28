"""Source-only reading aids. Signals are navigation, never stance, concepts or facts.

Re-use verified term postings and the existing attribution and stance vocabularies.
Persist only locations on revision pages. Query-time readers must rebind the
publication, page, term generation and signal before rendering any text.
"""
from bisect import bisect_right
from collections import Counter, defaultdict
import re

from ..claims import attribution, stance
from ..intelligence_claim_voice import SIGNAL
from ..intelligence_sentence_reading import sentence_rows
from ..knowledge_sources import digest


def require(ok):
    if not ok:
        raise ValueError("stale or inconsistent reading context")


def phrase(pattern):
    return re.compile(pattern, re.I)


# Each entry records only the first trigger of that kind in each sentence.
# Multiple kinds and all term occurrences are retained, including overlapping ones.
RULES = {
    "definition": (phrase(r"所谓|所謂|称之为|稱之為|意指|定义为|定義為|一词是指|概念是指|本文所指|这里所说的|\b(?:defined? as|definition of|by .{1,48} I mean|refers? to)\b"),),
    "condition": (stance._QUALIFICATION_RE,
                  phrase(r"仅限于|只适用于|适用范围|前提是|除非|限於|例外|條件|僅在|\b(?:unless|except|provided that|conditional on)\b")),
    "negation": (stance._ZH_NEGATION_RE, stance._EN_NEGATION_RE, phrase(r"並非|並不|不意味著")),
    "objection": (stance._CRITIQUE_RE, stance._OPPOSE_RE,
                  phrase(r"反例|不能解释|無法解釋|不成立|批評|反駁|与此相悖|\b(?:counterexample|refutation|inconsistent with)\b")),
    "revision": (stance._REFRAME_RE,
                 phrase(r"修正|更正|改正|纠正|重新考察|改变了看法|先前的看法|修訂|\b(?:revise[ds]?|reconsider(?:ed)?|correction to)\b")),
    "reported": (SIGNAL, attribution._QUOTED_RE,
                 phrase(r"主张|写道|据说|引自|转述|認為|寫道|轉述|\b(?:writes|argues? that|as quoted in)\b")),
    "speaker": (attribution._AUTHOR_RE,
                phrase(r"受访者|被调查者|受訪者|被访者|口述|访谈中|告诉我|对我说|告訴我|\b(?:informant|interviewee|told me)\b")),
    "method": (phrase(r"调查方法|研究方法|样本|抽样|比较对象|观察单位|分析单位|测量|田野|参与观察|資料來源|樣本|研究設計|\b(?:sample|sampling|fieldwork|unit of analysis|participant observation)\b"),),
    "note": (phrase(r"译者注|译注|编者注|编注|註釋|譯註|脚注|尾注|参见|參見|见注|注释|\b(?:footnote|translator['’]s note|see also|ibid)\b"),),
}

ROLES = tuple(RULES)
PROTOCOL = digest(["reading-context-1", 340, [
    [name, [[p.pattern, p.flags] for p in patterns]] for name, patterns in RULES.items()
]])


def signals(text, start):
    marks = []
    for kind, patterns in enumerate(RULES.values()):
        best = None
        for pattern in patterns:
            m = pattern.search(text)
            if m and (best is None or m.start() < best.start()):
                best = m
        if best:
            marks.append([kind, start + best.start(), start + best.end()])
    return marks


def page_rows(number, text, mentions):
    """Every mention is assigned exactly once, even across a sentence cut."""
    sentences = list(sentence_rows([(number, text)], max_chars=340))
    require("".join(text.split()) == "".join("".join(s.text.split()) for s in sentences))
    starts = [s.start for s in sentences]
    attached = defaultdict(list)
    for key, a, b in sorted(mentions, key=lambda x: (x[1], x[2], x[0])):
        i = bisect_right(starts, a) - 1
        require(i >= 0 and a < sentences[i].end and a < b <= len(text))
        attached[i].append([key, a, b])
    rows = []
    for i, sent in enumerate(sentences):
        marks = signals(sent.text, sent.start)
        if marks or i in attached:
            # A term can span a forced split. Do not attach cues from the next sentence.
            rows.append([sent.start, sent.end, marks, attached.get(i, [])])
    return rows, len(sentences)


def compile_guide(book, index, postings, check):
    mentions = defaultdict(list)
    for entry, ref in index.resolved(book, postings, check):
        seg, = ref["segments"]
        mentions[seg["page_number"]].append([entry["key"], seg["start"], seg["end"]])
    require(postings["snapshot"] == book.snapshot and postings["lexicon"] == index.fingerprint)
    pages = []
    counts = Counter()
    for page in book.pages:
        if page.number % 16 == 1:
            check()
        rows, count = page_rows(page.number, page.text, mentions.pop(page.number, []))
        counts.update(pages=1, sentences=count, rows=len(rows), blank=int(not page.text.strip()))
        if rows:
            pages.append([page.number, page.key, page.checksum, rows])
        for a, b, marks, forms in rows:
            counts.update(ROLES[i] for i, _, _ in marks)
            counts.update(mentions=len(forms), cooccurrence=int(bool(forms and marks)),
                          multiple_signals=int(len(marks)>1),
                          across_cut=sum(end > b for _, _, end in forms))
    require(not mentions and counts["mentions"] == sum(map(len, postings["hits"].values())))
    return dict(protocol=PROTOCOL, source=book.source, snapshot=book.snapshot, lexicon=index.fingerprint,
                counts=dict(counts), pages=pages, classification="navigation_only")


def verify_row(text, row, entries):
    """Reconstruct exact trigger and term offsets, without treating a match as attribution."""
    a, b, marks, forms = row
    require(0 <= a < b <= len(text) and signals(text[a:b], a) == marks and (marks or forms))
    for key, left, right in forms:
        require(a <= left < b and left < right <= len(text))
        term = entries[key]["term"]
        raw = text[left:right]
        require("".join(raw.split()) == "".join(term.split()))
        if re.search("[a-zA-Z]", term):
            require(" ".join(raw.split()) == " ".join(term.split()))
    return a, max([b, *(end for _, _, end in forms)])


def term_keys(entries, query, expand):
    """Expand only when the exact form names one unambiguous verified object."""
    require(type(query) is str and len(query) <= 160 and type(expand) is bool)
    name = " ".join(query.split())
    if not name:
        return None
    matched = {k for k, v in entries.items() if " ".join(v["term"].split()) == name}
    if not expand or not matched:
        return matched
    identities = {(entries[k]["kind"], entries[k]["target"]) for k in matched}
    require(len(identities) == 1 and next(iter(identities))[1] not in ("", "None"))
    return {k for k, v in entries.items() if (v["kind"], v["target"]) in identities}


def matches(row, role, keys):
    require(role in ("any", "term", *ROLES))
    _, _, marks, forms = row
    if keys is not None and not any(k in keys for k, _, _ in forms):
        return False
    if role == "term":
        return bool(forms)
    return role == "any" or any(ROLES[k] == role for k, _, _ in marks)


def browse(pages, role, keys, check):
    for i, (number, page_id, checksum, rows) in enumerate(pages):
        if i % 32 == 0:
            check()
        for row in rows:
            if matches(row, role, keys):
                yield number, page_id, checksum, row

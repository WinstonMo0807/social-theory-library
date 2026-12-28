"""Printed section and credit clues for the reviewer. Never assign the voice of a sentence."""
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
import re
from unicodedata import normalize

from ..academic_reading import digest, ensure
from ..retrieval import section_recall as section
from . import reading_attribution as ra

VERSION = "section-review-2"
LABELS = dict(series="丛书序", guide="导读或导读文章", comment="书前介绍或点评",
              translator="译者文字", editor="编者文字", named="序题附人名",
              foreword="序", preface="前言", signed="自序或著者前言", afterword="后记",
              acknowledgements="致谢", contents="目录", imprint="出版信息", index="索引或书目")
TITLES = {
    "guide": ("导读","導讀","阅读导引","閱讀導引"),
    "comment": ("名师点评","名師點評","经典作家小传","作者简介","作者簡介"),
    "translator": ("译者说明","译者前言","译者后记","译后记","译跋","譯者說明","譯者序","譯序","譯後記",
                   "translator’s preface","translator’s introduction","translator's introduction"),
    "editor": ("编者说明","编者按","编者前言","编者序","编者后记","編者序","編者說明",
               "editor's introduction","editor’s introduction","editor's preface","editor’s preface"),
    "signed": ("作者序","著者前言","作者前言","自序","自序言","作者自序"),
    "acknowledgements": ("致谢","致謝","acknowledgments","acknowledgements"),
    "contents": ("目录","目次","总目录","目錄","總目錄","contents","table of contents"),
    "index": ("索引","参考文献","參考文獻","bibliography","index"),
}
LINE = re.compile(r"[^\s][^\n\r]*")
PERSON = r"[\u3400-\u9fff]{1,6}(?:[·•・.][\u3400-\u9fff]{1,10})+"
BYLINE = re.compile(r"(?:" + PERSON + r")(?:\([A-Za-zÀ-ž.'’\-]+\))?")
DATE = re.compile(r"(?:[12]\d{3}年\d{1,2}月(?:\d{1,2}[日曰])?|[12]\d{3}年)(?:于[\u3400-\u9fff]{1,14})?")
SPECIAL = {"series","guide","comment","translator","editor","named","foreword","preface","afterword"}


def norm(value):
    return "".join(normalize("NFKC",value).casefold().split())


ROLES = {norm(k):v for k,v in section.HEADINGS.items()}
ROLES.update({norm(k):role for role, names in TITLES.items() for k in names})


def classify(raw):
    title = norm(raw)
    if title in ROLES:
        return ROLES[title] if ROLES[title] in LABELS else "boundary"
    if re.fullmatch(r"(?:《[^《》]{2,40}》|“[^”]{2,40}”|[^。！？；，]{1,32}丛书)?总序",title):
        return "series"
    if re.fullmatch(r"(?:序言?|序文)(?:" + PERSON + r")",title):
        return "named"
    if re.fullmatch(r"(?:\d{4}年)?(?:再版|修订版|新版|第[一二三四五六七八九十\d]+版)(?:序言?|前言)",title):
        return "preface"
    if re.fullmatch(r"图书在版编目\(cip\)数据", title):
        return "imprint"
    if (len(title) <= 55 and not re.search("[,。!?;]",title) and
            (section.NUMBERED.match(title) or re.match(r"第[一二三四五六七八九十\d]+部分",title)
             or re.match(r"chapter\s+[\divxlcdm]+\b",raw.strip(),re.I))):
        return "boundary"
    return None


def lines(page):
    return [(m.start(),m.start()+len(m.group().rstrip()),m.group().rstrip())
            for m in LINE.finditer(page.text)]


def running_title(text):
    top = text.lstrip().split("\n",1)[0].split("\r",1)[0]
    value = norm(top).strip("。,.:·、-—")
    if 6 <= len(value) <= 40 and re.fullmatch(r"[\u3400-\u9fff]+",value) and not classify(top):
        return value
    return ""


def marker(page, running=()):
    rows = lines(page)[:8]
    # Skip a recurring running head only when it is paired with a separate
    # romanized/OCR header. Keep the title offsets in the original text.
    if len(rows)>2 and running_title(page.text) in running:
        middle = norm(rows[1][2])
        if len(re.findall(r"[a-z]",middle))>=12 and not re.search(r"[\u3400-\u9fff]",middle):
            rows = rows[2:]
    rows = rows[:6]
    if rows and norm(rows[0][2]).isdigit():
        rows = rows[1:]
    if not rows:
        return None
    a,b,text = rows[0]
    role = classify(text)
    if len(rows)>1 and len(norm(text)) == 1:
        combined = classify(text+rows[1][2])
        if combined:
            role, b = combined, rows[1][1]
    if not role:
        return None
    # A heading repeated in a list of chapters does not start a signed contribution.
    # A chapter may open by discussing an earlier one. Count consecutive,
    # distinct title lines *after* the opening, never two bare number matches.
    following = set()
    for pos,_,t in rows:
        if pos <= b:
            continue
        match = section.NUMBERED.match(norm(t)) or section.NUMBERED.match(t)
        if not match or classify(t) != "boundary":
            break
        following.add(norm(match.group()))
    if role != "contents" and len(following) >= 2:
        role = "contents"
    credit = None
    if role in SPECIAL and len(rows)>1 and b < rows[1][0] and BYLINE.fullmatch(norm(rows[1][2])):
        credit = rows[1][:2]
    return role, a, b, credit


def signature(page):
    rows = lines(page)[-5:]
    for first,last in zip(rows,rows[1:]):
        name = norm(first[2])
        if (DATE.fullmatch(norm(last[2])) and not classify(first[2]) and
                (re.fullmatch(r"[\u3400-\u9fff]{2,4}",name) or BYLINE.fullmatch(name))):
            return first[0],last[1]
    return None


@dataclass(frozen=True)
class Opening:
    role: str
    start: tuple
    title: dict
    credit: dict | None
    closing: dict | None


class Sections:
    """Half-open intervals between observed markers, never entire-page ownership."""
    def __init__(self, book, check):
        self.book = book
        self.cuts, self.items = [], []
        def change(at, row):
            ensure(not self.cuts or at > self.cuts[-1], "unordered_sections")
            self.cuts.append(at)
            self.items.append(row)
        recurrent = Counter(running_title(page.text) for page in book.pages)
        running = {v for v,count in recurrent.items() if v and count>=3}
        for page in book.pages:
            if page.number % 32 == 1:
                check()
            n = page.number
            mark = marker(page,running)
            previous = self.items[-1] if self.items else None
            if mark:
                role,a,b,credit = mark
                heading = book.evidence([(n,a,b)])
                same = previous and role == previous.role and not credit and (
                    norm(book.verify(previous.title)[0]) == norm(page.text[a:b]))
                if not same:
                    if role == "boundary":
                        change((n,a),None)
                    else:
                        byline = book.evidence([(n,*credit)]) if credit else None
                        change((n,a),Opening(role,(n,a),heading,byline,None))
            active = self.items[-1] if self.items else None
            if not active:
                continue
            sign = signature(page) if active.role not in ("contents","imprint","index") else None
            if sign and (n,sign[0]) > active.start:
                self.items[-1] = Opening(active.role,active.start,active.title,active.credit,
                                         book.evidence([(n,*sign)]))
                change((n,sign[1]),None)
            elif active.role == "imprint":
                change((n,len(page.text)),None)

    def cover(self, ref):
        self.book.verify(ref)
        spans = {}
        for seg in ref["segments"]:
            n,a,b = seg["page_number"],seg["start"],seg["end"]
            i = bisect_right(self.cuts,(n,a))-1
            finish = bisect_right(self.cuts,(n,b-1))
            for j in range(i,finish):
                opening = self.items[j] if j >= 0 else None
                spans[opening.start if opening else None] = opening
        return spans

    def assess(self, entry):
        unit = entry["unit"]
        ensure(unit["voice"]=="未明" and not unit["speaker_verified"] and not unit["publication_eligible"]
               and not unit["retrieval_eligible"], "not_draft")
        spans, assigned = {}, []
        for selected in entry["selected"]:
            if selected["role"] != "supports":
                continue
            piece = self.cover(selected["ref"])
            spans.update(piece)
            assigned.append([selected["ref"]["id"],[r.title["id"] for r in piece.values() if r]])
        ensure(assigned,"missing_grounds")
        if not any(spans.values()):
            return None
        hints = [v for v in spans.values() if v]
        roles = sorted({r.role for r in hints})
        refs = [(label, ref) for h in hints for label,ref in
                (("相邻篇题",h.title),("题下疑似署名",h.credit),("篇末疑似落款",h.closing)) if ref]
        navigational = bool({"contents","index","imprint"}.intersection(roles))
        mixed = len(spans) > 1
        author = unit["suggested_voice"] == "作者"
        uncertain = mixed or navigational or (author and bool(SPECIAL.intersection(roles)))
        return dict(roles=roles, assigned=assigned, anchors=[[k,r] for k,r in refs],
                    mixed=mixed, suggested_author=author,
                    navigation=navigational, review_owner=uncertain, speaker_verified=False,
                    publication_eligible=False, retrieval_eligible=False)


def analyze(view, check):
    if not view.entries:
        return {}
    index = Sections(view.book,check)
    output = {}
    for uid,entry in view.entries.items():
        check()
        row = index.assess(entry)
        if row:
            output[uid] = dict(row,unit=uid,snapshot=view.book.snapshot)
    return output


def totals(rows):
    result = Counter(with_marker=len(rows))
    for hint in rows.values():
        result.update(hint["roles"])
        result.update(mixed=int(hint["mixed"]), navigation=int(hint["navigation"]),
                      suggested_author=int(hint["suggested_author"]), review_owner=int(hint["review_owner"]))
        result.update(credit=int(any(k=="题下疑似署名" for k,_ in hint["anchors"])),
                      signature=int(any(k=="篇末疑似落款" for k,_ in hint["anchors"])))
    return dict(result)


def cards(view, findings, contexts, query, check):
    """One card for the same draft across heading, voice and contribution checks."""
    ensure(contexts.keys() <= view.entries.keys() <= findings.keys(), "wrong_scope")
    candidates = [uid for uid in view.entries if findings[uid]["reasons"] or uid in contexts]
    candidates.sort(key=lambda uid:(not findings[uid]["hold"],
                                    not contexts.get(uid,{}).get("review_owner"),
                                    not ra.CAUTION.intersection(findings[uid]["reasons"])))
    for uid in candidates:
        check()
        selection = ra._Selected(view, [uid])
        selection.entries = {uid:view.entries[uid]}
        info = contexts.get(uid)
        if findings[uid]["reasons"]:
            card, = ra.cards(selection, findings, "", check)
        else:
            card, = selection.cards("all","",check)
            card["kind"] = ""
            card["text"] = "先核直接依据和发言者。\n"+card["text"]
        if info:
            ids = [part["ref"]["id"] for part in view.entries[uid]["selected"] if part["role"]=="supports"]
            ensure(info["unit"]==uid and info["snapshot"]==view.book.snapshot
                   and ids == [pid for pid,_ in info["assigned"]] and not info["speaker_verified"]
                   and not info["retrieval_eligible"] and not info["publication_eligible"], "stale_section")
            names = "、".join(LABELS[k] for k in info["roles"])
            notice = ["先核直接依据和发言者。", "相邻篇题提示 · "+names]
            if info["navigation"]:
                notice.append("可能引用目录、书目或出版信息，请另查正文。")
            if info["mixed"]:
                notice.append("直接依据跨越不同篇题或尚未划清的范围。")
            if info["suggested_author"]:
                notice.append("“作者”是机器建议，须分别核对本篇撰者和原句发言者。")
            notice.append("篇题只提示核读范围，不能确认本句归属。")
            headings = {}
            for i,(label,ref) in enumerate(info["anchors"],1):
                view.book.verify(ref)
                page = ref["segments"][0]["page_number"]
                if label == "相邻篇题":
                    headings[ref["id"]] = page
                card["evidence"].append((ref,f"篇章〔{i}〕{label}"))
            for i,(_,titles) in enumerate(info["assigned"],1):
                if titles:
                    notice.append(f"直接依据 {i} · 回查篇题所在 PDF 页 " +
                                  "、".join(str(headings[t]) for t in titles))
            card["text"] = "\n".join(notice)+"\n"+card["text"].removeprefix("先核直接依据和发言者。").lstrip()
            card["kind"] = " · ".join(filter(None,[names,card["kind"]]))
            card["id"] = digest([VERSION,card["id"],info])
        if not query or query in card["text"] or query in card["kind"] or any(
                query in "".join(view.book.verify(ref)) for ref,_ in card["evidence"]):
            yield card

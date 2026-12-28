"""Locate each *supporting clause* against its actual heading and first-pass speaker cues.

Do not infer authorship, truth or intellectual descent. No source is made less searchable.
"""
from collections import Counter
from unicodedata import category

from ..academic_reading import digest, ensure
from . import book_review, reading_register as rr

VERSION = "support-check-1"
SIGNS = dict(heading="全部直接依据只有标题",part="部分依据只含标题",mixed="同一依据含标题及其他文字",
             body="原句含标题，所选依据在标题外",reported="初读引述，稿件建议作者",
             interview="初读访谈，稿件建议作者",note="初读注释，稿件建议作者",
             contents="有目录式排版",anomaly="初读原文异常")
CAUTION = {"reported","interview","note"}
REPORT = {"引述":"reported","访谈":"interview","注释":"note"}


def inspect(book,entry,labels,title):
    u = entry["unit"]
    ensure(u["voice"]=="未明" and not u["speaker_verified"] and
           not u["retrieval_eligible"] and not u["publication_eligible"],"wrong_authority")
    clauses = []
    for selected in entry["selected"]:
        if selected["role"]!="supports":
            continue
        parent,ref = selected["parent"],selected["ref"]
        parent_id = parent["id"]
        text = "".join(book.verify(ref))
        book.verify(parent)
        ensure(all(any(x==n and a<=left<right<=b for x,a,b in rr.ranges(parent))
                   for n,left,right in rr.ranges(ref)),"outside_parent")
        ensure(parent_id in labels and labels[parent_id] in rr.bc.oc.cr.LABELS,"missing_initial_label")
        label = labels[parent_id]
        overlap = rr.heading_use(book,ref,title)
        reasons = []
        if overlap:
            # Symbols outside the heading may be substantive (e.g. a currency or math symbol).
            # Only whitespace and punctuation can be ignored for an automatic hold.
            (page,start,stop), = rr.ranges(title)
            outside = (c for (n,a,b),segment in zip(rr.ranges(ref),book.verify(ref),strict=True)
                       for i,c in enumerate(segment,a) if n!=page or not start<=i<stop)
            only_text = all(c.isspace() or category(c).startswith("P") for c in outside)
            reasons.append("part" if only_text else "mixed")
        elif rr.heading_use(book,parent,title):
            reasons.append("body")
        if u["suggested_voice"]=="作者" and label in REPORT:
            reasons.append(REPORT[label])
        if label=="原文异常":
            reasons.append("anomaly")
        if rr.CONTENTS.search(text):
            reasons.append("contents")
        clauses.append([ref["id"],parent_id,label,reasons])
    ensure(clauses,"no_support")
    risks = {k for row in clauses for k in row[-1]}
    only = all("part" in row[-1] for row in clauses)
    if "part" in risks or "mixed" in risks:
        # Keep individual body-only details without labeling the entire draft as body-only.
        risks.discard("body")
    if only:
        risks.remove("part")
        risks.add("heading")
    return dict(clauses=clauses,reasons=sorted(risks),hold=only,voice="未明",
                publication_eligible=False,retrieval_eligible=False)


def assess(book,part,records,fetch,check):
    queue = fetch(part["queue"])
    atlas = fetch(queue["atlas"])
    ensure(book.snapshot==queue["snapshot"]==atlas["snapshot"]==part["entry"]["snapshot"]
           and book.source["edition"]==part["edition"]==atlas["edition"]
           and digest(queue)==part["queue"] and digest(atlas)==queue["atlas"]
           and [r["id"] for r in records]==[b[-1] for b in part["entry"]["bindings"]],"wrong_inputs")
    inputs = {}
    for i,job in enumerate(queue["runs"]):
        check()
        for packet in job["packets"]:
            ensure(packet["input"] not in inputs,"duplicate_packet")
            inputs[packet["input"]] = i
    result = {}
    for r in records:
        check()
        ensure(digest({k:v for k,v in r.items() if k!="id"})==r["id"],"changed_record")
        i = inputs[r["source"]["initial"]]
        title = atlas["runs"][i]["title"]
        labels = {c["id"]:c["label"] for c in r["coverage"]}
        for entry in r["entries"]:
            uid = entry["unit"]["id"]
            ensure(uid not in result,"duplicate")
            result[uid] = dict(inspect(book,entry,labels,title),record=r["id"],section=i)
    ensure(len(result)==part["summary"]["counts"]["drafts"],"lost_unit")
    return result


def totals(findings):
    stats = Counter(drafts=len(findings))
    for result in findings.values():
        stats.update(result["reasons"])
        stats.update(clauses=len(result["clauses"]),review=int(bool(result["reasons"])),
                     speaker=int(bool(CAUTION.intersection(result["reasons"]))))
    return stats


def eligible(visible,findings):
    return {uid for uid,row in findings.items() if uid in visible and not row["hold"]}


class _Selected(book_review.EditionReview):
    def __init__(self,view,chosen):
        self.book,self.entries,self.lines,self.chosen = view.book,view.entries,view.lines,chosen

    def groups(self,focus):
        for uid in self.chosen:
            yield None,(uid,)


def cards(review,findings,query,check):
    """One card per distinct draft, with the original statements, roles and selected spans."""
    ensure(review.entries.keys()<=findings.keys(),"unassessed")
    candidates = [uid for uid in review.entries if findings[uid]["reasons"]]
    candidates.sort(key=lambda u:(not findings[u]["hold"],not CAUTION.intersection(findings[u]["reasons"])))
    formatter = _Selected(review,candidates)
    for uid,card in zip(candidates,formatter.cards("all","",check),strict=True):
        row = findings[uid]
        reasons = "、".join(SIGNS[k] for k in row["reasons"])
        status = ("仅暂缓由本稿自动提名对读，原文和旧稿仍可核查。" if row["hold"] else
                  "线索不能单独判定稿件有误。")
        details = []
        for n,(_,_,label,signs) in enumerate(row["clauses"],1):
            note = "、".join(SIGNS["heading" if k=="part" and row["hold"] else k] for k in signs)
            details.append(f"依据 {n} · 初读{label}"+(" · "+note if note else ""))
        text = "\n".join(["先核直接依据和发言者。"+status,*details,card["text"]])
        if query and query not in text and query not in reasons and not any(
                query in "".join(review.book.verify(ref)) for ref,_ in card["evidence"]):
            continue
        yield dict(card,id=digest([VERSION,card["id"],row]),kind=reasons,text=text)

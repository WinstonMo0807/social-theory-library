"""Private reading queue for newly compiled proposals. No new interpretation or stored decision."""
from collections import defaultdict
from dataclasses import replace

from ..academic_reading import digest, ensure
from . import book_review, reading_attribution, reading_gaps, scope_evidence

VERSION = "increment-review-1"
WINDOWS = {"#近一次":1, "#近三次":3, "#近六次":6}
FOCUS = {"#发言待核":"speaker", "#邻句转折":"neighbour", "#反证与修正":"response",
         "#同段异用":"different", "#限定待查":"limit", "#范围空白":"blank", "#提示补读":"revisit"}
CONTRAST = {"限定","异议","自我修正"}


def parse(query):
    """Only consume recognized prefix tags. Preserve punctuation and spaces in the search text."""
    span,tag = None,None
    rest = query.strip()
    while rest:
        word,_,tail = rest.partition(" ")
        if word in WINDOWS:
            ensure(span is None,"duplicate_window")
            span = WINDOWS[word]
        elif word in FOCUS:
            ensure(tag is None,"duplicate_focus")
            tag = FOCUS[word]
        else:
            break
        rest = tail.lstrip()
    return span or 1,tag,rest


def arrivals(indexed, active, previous):
    """A previously held draft that becomes available again is not a new proposal."""
    ensure(indexed.keys()<=set(active),"unavailable_draft")
    return indexed.keys()-previous.keys()


def adjacent(record, parents):
    """Only immediately consecutive rows from the identical, verified reading interval."""
    lines = record["coverage"]
    ids = [c["id"] for c in lines]
    ensure(parents and parents<=set(ids) and len(ids)==len(set(ids)),"wrong_parents")
    for i,c in enumerate(lines):
        if c["id"] in parents or c["label"] not in CONTRAST:
            continue
        if (i and ids[i-1] in parents) or (i+1<len(ids) and ids[i+1] in parents):
            yield c["id"],c["label"]


def concerns(view, record, node, finding):
    uid = node["target"]
    entry = view.entries[uid]
    unit = entry["unit"]
    ensure(not finding["hold"] and finding["record"]==node["record"]==record["id"]
           and finding["voice"]=="未明" and not finding["publication_eligible"]
           and not finding["retrieval_eligible"],"wrong_finding")
    flags,detail = set(),defaultdict(list)
    labels = {c["id"]:c["label"] for c in record["coverage"]}
    parents = set()
    for p in entry["selected"]:
        parent,pid,role = p["parent"]["id"],p["ref"]["id"],p["role"]
        ensure(parent in labels and (uid,role) in view.citations[pid],"missing_evidence")
        parents.add(parent)
        first = labels[parent]
        if first in reading_attribution.REPORT:
            flags.add("speaker")
            detail[parent].append(f'初读标为{first}，须分清本句和稿件所指的发言者')
        if first=="限定" or role=="qualifies":
            flags.add("limit")
        if first in ("异议","自我修正") or role in ("opposes","revises"):
            flags.add("response")
        if first in CONTRAST:
            detail[parent].append(f'初读标为{first}，另核其所指')
        others = {r for peer,r in view.citations[pid] if peer!=uid and r!=role}
        if others:
            flags.add("different")
            detail[pid].append("同一选段在其他可核稿中另作"+"、".join(
                book_review.ROLES[r] for r in sorted(others)))
    if reading_attribution.CAUTION.intersection(finding["reasons"]):
        flags.add("divergent")
    if "outside" in node["tags"]:
        flags.update(("outside","limit"))
    if "blank" in node["tags"]:
        flags.add("blank")
    if "check" in node["tags"] or "unclear" in node["tags"]:
        flags.add("check")
    if unit["revisit"]:
        flags.add("revisit")
    nearby = list(adjacent(record,parents))
    if nearby:
        flags.add("neighbour")
    return flags,detail,nearby


def review_order(rows):
    # A queue for verifying attributions and omitted context, never a relevance or credibility score.
    keys = ("divergent","response","outside","neighbour","different","speaker","limit","check","blank","revisit")
    return sorted(rows,key=lambda row:tuple(k not in row[1] for k in keys))


def render(view, audit, node, flags, details, nearby, record, check):
    single = replace(audit,batches=[[node]])
    card, = scope_evidence.cards(view,single,"",check)
    refs = card["evidence"]
    numbers = {ref["id"]:i for i,(ref,_) in enumerate(refs,1)}
    ensure(len(numbers)==len(refs),"duplicate_evidence")
    extra = []
    if "divergent" in flags:
        extra.append("机稿建议归给作者，初读对直接依据另有归属提示。先辨明这是谁的表述。")
    for pid,notes in details.items():
        extra.append(f'〔{numbers[pid]}〕'+"。".join(dict.fromkeys(notes))+"。")
    context = {p["id"]:p for p in record["context"]}
    for pid,first in nearby:
        ref = context[pid]
        view.book.verify(ref)
        if pid not in numbers:
            numbers[pid]=len(refs)+1
            refs.append((ref,f'〔{numbers[pid]}〕邻句 · 仅供对照'))
        else:
            ensure(refs[numbers[pid]-1][0]==ref,"wrong_neighbour")
        extra.append(f'邻句〔{numbers[pid]}〕初读标为{first}。只供核对，是否涉及本稿待查。')
    if "outside" in flags:
        extra.append("同句的范围措辞没有完整落入所选文字，需核原句。")
    if "blank" in flags:
        extra.append("机稿未写范围，原书是否明示须另查。")
    title = "、".join(k[1:] for k,v in FOCUS.items() if v in flags) or "逐项核引"
    text = "\n".join(extra+[card["text"]])
    return dict(id=digest([VERSION,node["target"]]),kind="新增机稿 · "+title,
                text=text,evidence=refs)


def cards(view, records, findings, fresh, tag, phrase, check):
    """Retain every current use of an exact clause, but only return new draft IDs."""
    ensure(fresh<=view.entries.keys()<=findings.keys(),"outside_view")
    subset = book_review.EditionReview(view.book,records,fresh,check)
    audit = scope_evidence.project(subset,records,check)
    by_id = {r["id"]:r for r in records}
    pending = []
    for group in audit.batches:
        for node in group:
            check()
            uid = node["target"]
            row = by_id[node["record"]]
            flags,detail,nearby = concerns(view,row,node,findings[uid])
            if tag and tag not in flags:
                continue
            if phrase:
                unit = view.entries[uid]["unit"]
                refs = {p["parent"]["id"] for p in view.entries[uid]["selected"]} | set(unit["revisit"])
                refs.update(p for p,_ in nearby)
                if (not any(phrase in unit[k] for k in ("question","statement","scope"))
                        and not any(phrase in "".join(view.book.verify(ref)) for ref in row["context"]
                                    if ref["id"] in refs)):
                    continue
            pending.append((node,flags,detail,nearby,row))
    for row in review_order(pending):
        check()
        card = render(view,audit,*row,check)
        yield from reading_gaps.caution((card,),[row[-1]])

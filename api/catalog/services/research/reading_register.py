"""A text-free register of the first reading, including sections with no second-pass draft."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re

from ..academic_reading import digest, ensure
from . import book_compilation as bc, compilation_receipts

STATUS = "reading-register.status.jsonl"
VERSION = "reading-register-1"
# Only identify a typographic cue. A page number, title or date alone proves nothing.
CONTENTS = re.compile(r"(?:[.．·•]{4,}|…{2,})\s*(?:[0-9０-９]{1,4}|[ivxlcdmIVXLCDM]{1,8})(?=$|[\s。；;])")
TAGS = ("标题","题文","目录","未归章","引语","归属","仅初读","已二读","跨页","有引据","异常")
QUOTE = {"quoted_before","quote_continues","nested","unmatched_close"}


def rules():
    return digest([VERSION,sha256(Path(__file__).read_bytes()).hexdigest(),bc.signature()])


def ranges(proof):
    return [[s["page_number"],s["start"],s["end"]] for s in proof["segments"]]


def heading_use(book,proof,title):
    """Classify overlap on the actual revision, never on a fuzzy match to a title."""
    if not title:
        return None
    book.verify(title)
    pieces = []
    overlaps = False
    for (page,a,b),text in zip(ranges(proof),book.verify(proof),strict=True):
        for n,left,right in ranges(title):
            if n==page and max(a,left)<min(b,right):
                overlaps = True
                text = text[:max(0,left-a)]+" "* (min(b,right)-max(a,left))+text[right-a:]
        pieces.append(text)
    if not overlaps:
        return None
    return "题文" if any(c.isalnum() for c in "".join(pieces)) else "标题"


def marks(book,run,line,label,cell,voices):
    ref = line.proof
    text = "".join(book.verify(ref))
    result = []
    title = heading_use(book,ref,run.get("title"))
    if title:
        result.append(title)
    if CONTENTS.search(text):
        result.append("目录")
    if run["kind"]=="unassigned":
        result.append("未归章")
    quote = (label in ("引述","访谈","注释") or QUOTE.intersection(line.flags)
             or {"reported","speaker"}.intersection(line.signals)
             or any(c in text for c in ("“","”","「","」","『","』",'"')))
    if quote:
        result.append("引语")
    if len(ref["segments"])>1:
        result.append("跨页")
    if label=="原文异常":
        result.append("异常")
    result.append("已二读" if cell else "仅初读")
    uses = []
    if cell:
        ensure(cell["label"]==label and cell["id"]==ref["id"],"changed_role")
        for uid,role,excerpt in cell["uses"]:
            uses.append([uid,role,voices[uid],excerpt])
        if uses:
            result.append("有引据")
        if (quote or title or "目录" in result) and any(
                role=="supports" and voice=="作者" for _,role,voice,_ in uses):
            result.append("归属")
    return result,uses


def collect(book,plan,part,records,fetch,check):
    """Called with a current authorized volume. Reconstruct every first answer before indexing."""
    entry = part["entry"]
    queue = fetch(part["queue"])
    atlas = fetch(queue["atlas"])
    ledger = fetch(entry["ledger"])
    ensure(part["edition"]==book.source["edition"] and entry["snapshot"]==book.snapshot
           and digest(ledger)==entry["ledger"] and digest(queue)==part["queue"]
           and ledger==bc.rp.project(queue,atlas,fetch(part["legacy"]),ledger["replies"])
           and [b[-1] for b in entry["bindings"]]==[r["id"] for r in records]
           and bc.summarize(atlas,queue,ledger,records)==part["summary"],"changed_reading")
    read = compilation_receipts.bound(fetch,ledger,entry)
    cells,voices = {},{}
    for rec in records:
        check()
        for child in rec["coverage"]:
            ensure(child["id"] not in cells,"duplicate_second")
            cells[child["id"]] = child
        for e in rec["entries"]:
            u = e["unit"]
            ensure(u["id"] not in voices and not u["speaker_verified"] and u["voice"]=="未明"
                   and not u["publication_eligible"] and not u["retrieval_eligible"],"not_draft")
            voices[u["id"]] = u["suggested_voice"]
    answer = lambda h:read(h,ledger["replies"][h])
    packets = bc.oc.packets(book,plan,atlas,queue,ledger,queue["model"],answer,check)
    saved = []
    seen = set()
    for packet,rows in packets:
        check()
        i = packet.run
        run = atlas["runs"][i]
        for j,(mid,label) in enumerate(packet.roles,packet.start):
            line = rows[j]
            ensure(line.proof["id"]==mid and mid not in seen,"wrong_line")
            seen.add(mid)
            tags,uses = marks(book,run,line,label,cells.pop(mid,None),voices)
            saved.append([i,j,line.stream,mid,ranges(line.proof),label,tags,uses])
    total = part["summary"]["counts"]
    ensure(len(saved)==total["first"] and not cells and
           sum("已二读" in row[6] for row in saved)==total["second"]
           and len(voices)==total["drafts"],"lost_lines")
    return dict(snapshot=book.snapshot,edition=part["edition"],part=digest(part),rows=saved,
                state=VERSION,publication=False,academic_acceptance=None)


def summary(index):
    total = Counter()
    for row in index["rows"]:
        total.update(row[6])
        total["初读"]+=1
        total["初读"+row[5]]+=1
    return total


def available(state,scope,fetch):
    if not state or state.get("state")!=VERSION or state.get("scope")!=scope or state.get("rules")!=rules():
        return None
    report = fetch(state["checkpoint"])
    ensure(report["scope"]==scope and report["rules"]==state["rules"] and
           report["publication"] is False and report["academic_acceptance"] is None, "wrong_index")
    return report


def filters(query):
    wanted = set()
    rest = query.strip()
    while rest.startswith("#"):
        name,_,rest = rest[1:].partition(" ")
        ensure(name in TAGS or name in bc.oc.cr.LABELS,"unknown_role")
        wanted.add(name)
        rest = rest.lstrip()
    return wanted,rest


def cards(book,part,index,query,check):
    ensure(index["state"]==VERSION and index["publication"] is False and index["academic_acceptance"] is None
           and index["edition"]==part["edition"]==book.source["edition"] and
           index["snapshot"]==book.snapshot==part["entry"]["snapshot"] and index["part"]==digest(part)
           and len(index["rows"])==part["summary"]["counts"]["first"],"stale_register")
    wanted,phrase = filters(query)
    rows = index["rows"]
    def locate(row):
        ref = book.evidence(row[4])
        ensure(ref["id"]==row[3],"wrong_original")
        return ref
    for n,row in enumerate(rows):
        if n%20==0:
            check()
        run,j,stream,mid,_,label,tags,uses = row
        if not wanted <= set(tags+[label]):
            continue
        ref = locate(row)
        if phrase and phrase not in "".join(book.verify(ref)):
            continue
        text = [f"区间 {run+1} 第 {j+1} 句。初读是机器建议，未核定发言者。"]
        if "归属" in tags:
            text.append("机器稿把这里用作作者判断的依据，须核对引文、标题或目录位置。")
        if "题文" in tags:
            text.append("同一句含已定位的标题和其他文字，先核对分界。")
        if "目录" in tags:
            text.append("有目录式引导点与页码，不能据此判定为目录。")
        if "未归章" in tags:
            text.append("未归入可靠章目，保留原来的物理次序。")
        if uses:
            roles = defaultdict(set)
            for uid,role,voice,excerpt in uses:
                roles[voice].add(uid)
            text.append("机器稿发言建议（可重叠）　"+"、".join(f"{v} {len(u)} 份" for v,u in roles.items()))
        evidence = [(ref,"目标原句 · 初读"+label)]
        for step,name in ((-1,"前一句"),(1,"后一句")):
            if 0<=n+step<len(rows):
                other = rows[n+step]
                if other[:3]==[run,j+step,stream]:
                    evidence.append((locate(other),name+" · 仅供核对"))
        yield dict(id=digest([VERSION,book.snapshot,row]),kind="初读"+label+" · "+"、".join(tags),
                   text="\n".join(text),evidence=evidence)

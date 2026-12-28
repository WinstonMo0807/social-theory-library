"""Reverse navigation from a catalogue work to another work's text. No citation inference."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from ..academic_reading import digest, ensure
from ..retrieval import scholarly_context as ctx
from .reading_terms import vocabulary_keys

VERSION = "work-mentions-1"
MODES = ("work_mentions","work_brackets","work_pages","work_quotes")
PAIRS = {"《":"》","〈":"〉","︽":"︾","︿":"﹀"}
SPACE = re.compile(r"\s*")
# Keep page markers and quoted words independent. Either may concern a different work.
NUMBER = r"[0-9０-９]{1,5}"
PAGE = re.compile(r"(?:第\s*"+NUMBER+r"(?:\s*[-—–－至~～]\s*"+NUMBER+r")?\s*[页頁]"
                  r"|\bpp?\.\s*[0-9]{1,5}(?:\s*[-–—]\s*[0-9]{1,5})?(?![0-9]))",re.I)
QUOTED = re.compile(r'“[^“”\n]{6,160}”|「[^「」\n]{6,160}」|『[^『』\n]{6,160}』|"[^"\n]{6,160}"')


def code():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def hints(text,left,right):
    """Character intervals on the page with the mention, never a target PDF page."""
    start,end = max(0,left-180),min(len(text),right+180)
    ensure(type(left) is type(right) is int and 0<=left<right<=len(text),"bad_title")
    a = start+len(text[start:left].rstrip())-1
    b = SPACE.match(text,right,end).end()
    result = {}
    if a>=start and b<end and text[a] in PAIRS and PAIRS[text[a]]==text[b]:
        result["brackets"]=[a,b+1]
    for kind,pattern,radius in (("pages",PAGE,95),("quotes",QUOTED,180)):
        options = []
        for x,y in ((max(0,left-radius),left),(right,min(len(text),right+radius))):
            for match in pattern.finditer(text,x,y):
                i,j = match.span()
                gap = text[j:left] if j<=left else text[right:i]
                if "\n\n" not in gap and (kind!="quotes" or len("".join(text[i+1:j-1].split()))>=6):
                    options.append((len(gap),i,j))
        if options:
            result[kind]=list(min(options)[1:])
    return result


def vocabulary(index):
    identities=vocabulary_keys(index)
    return {k:row["target"] for k,row in index.entries.items()
            if row["kind"]=="work" and row["target"] not in ("","None",None)
            and identities.get(k)==("object","work",row["target"])}


def positions(book,part,index,targets,check):
    """Materialize just the matching locations, once per revision. No page text or guessed edition."""
    src = book.source
    ensure(part["lexicon"]==index.fingerprint and part["snapshot"]==book.snapshot
           and part["protocol"]==ctx.PROTOCOL and part["classification"]=="navigation_only"
           and part["source"]==src, "changed_guide")
    output = []
    seen = set()
    for n,pid,checksum,rows in part["pages"]:
        check()
        ensure(1<=n<=len(book.pages),"wrong_page")
        page = book.pages[n-1]
        ensure((page.key,page.checksum)==(pid,checksum),"page_changed")
        for row in rows:
            for k,a,b in row[3]:
                target = targets.get(k)
                if not target or target==src["work"] or (n,a,b,target) in seen:
                    continue
                ctx.verify_row(page.text,row,index.entries)
                seen.add((n,a,b,target))
                ref = book.evidence([(n,a,b)])
                book.verify(ref)
                # Keep one word and the original sentence bounds, not other catalogue identities.
                marks = hints(page.text,a,b)
                uid = digest([VERSION,src["work"],ref["id"],target])
                output.append([n,pid,checksum,row[:2],k,a,b,marks,uid])
    return sorted(output,key=lambda x:(x[0],x[5],x[6],x[4]))


def table(manifest,guide,index,records,check):
    """Control direction and link count across editions of the same work."""
    targets=vocabulary(index)
    ensure(records.keys()==guide["books"].keys() and index.fingerprint==guide["lexicon"],"changed_shelf")
    links,counts,seen = {},Counter(),set()
    for ed,rows in records.items():
        check()
        src = guide["books"][ed]
        for n,pid,checksum,bounds,k,a,b,marks,uid in rows:
            ensure(k in targets and targets[k]!=src["work"] and uid not in seen,"duplicate_or_self")
            seen.add(uid)
            counts.update(marks.keys())
            groups = links.setdefault(targets[k],{})
            groups.setdefault(ed,[]).append([n,pid,checksum,bounds,k,a,b,marks,uid])
    return dict(version=VERSION,code=code(),manifest=manifest,lexicon=index.fingerprint,
                links=links,counts=dict(counts,total=len(seen),targets=len(links)),
                publication=False,classification="navigation_only")


def select(data,manifest,index,allowed,mode,query,expand,check):
    """Intersect both endpoints with this request before enumerating any candidates."""
    ensure(data["version"]==VERSION and data["manifest"]==manifest and data["code"]==code()
           and data["lexicon"]==index.fingerprint and data["publication"] is False
           and data["classification"]=="navigation_only" and mode in MODES,"changed_backlinks")
    targets = vocabulary(index)
    works = {item["work"] for item in allowed.values()}
    if len(works)<2:
        return
    name=query.strip()
    if len(name)>2 and PAIRS.get(name[0])==name[-1]:
        name=name[1:-1].strip()
        if not name:
            return
    exact = ctx.term_keys(index.entries,name,False) if name else None
    selected = works if exact is None else {targets[k] for k in exact if k in targets}&works
    for work in sorted(selected):
        check()
        bucket=data["links"].get(work,{})
        for ed in sorted(allowed.keys() & bucket.keys()):
            ensure(allowed[ed]["work"]!=work,"self_mention")
            for n,pid,checksum,bounds,k,a,b,marks,uid in bucket[ed]:
                ensure(targets.get(k)==work,"wrong_endpoint")
                if exact is not None and not expand and k not in exact:
                    continue
                if mode!="work_mentions" and mode.removeprefix("work_") not in marks:
                    continue
                frame=dict(term=k,left=a,right=b,target=work,marks=marks,id=uid)
                yield ed,n,pid,checksum,[*bounds,[],[[k,a,b]]],frame


def bind(page,source,frame,index,bounds):
    """Recompute the position, current page and cues before showing a single lead."""
    a,b = frame["left"],frame["right"]
    word = index.entries[frame["term"]]
    ensure(word["kind"]=="work" and word["target"]==frame["target"]!=source["work"]
           and bounds[0]<=a<bounds[1]<=len(page.text) and b>a and b<=len(page.text)
           and source["rev"]==str(page.document_revision_id) and digest(page.text)==page.content_hash,
           "different_mention")
    raw = page.text[a:b]
    ensure("".join(raw.split())=="".join(word["term"].split()) and
           (not re.search("[a-zA-Z]",word["term"]) or " ".join(raw.split())==" ".join(word["term"].split())),
           "wrong_letters")
    ref = digest([source["rev"],[(str(page.pk),a,b,digest(raw))]])
    ensure(frame["id"]==digest([VERSION,source["work"],ref,frame["target"]])
           and hints(page.text,a,b)==frame["marks"],"changed_mention")
    spans = [[a,b],*frame["marks"].values()]
    start,end = min([bounds[0],*(i for i,_ in spans)]),max([bounds[1],*(j for _,j in spans)])
    labels=[f"原字「{raw}」 [{a}, {b})"]
    if "brackets" in frame["marks"]:
        labels.append("完整书名号")
    if "pages" in frame["marks"]:
        i,j=frame["marks"]["pages"]
        labels.append(f"邻近页码「{page.text[i:j]}」 [{i}, {j})")
    if "quotes" in frame["marks"]:
        i,j=frame["marks"]["quotes"]
        labels.append(f"邻近引号 [{i}, {j})")
    return start,end," · ".join(labels)

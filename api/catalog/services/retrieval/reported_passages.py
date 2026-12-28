"""Read reported speech by printed endpoints. No implicit assertion about any author."""
from bisect import bisect_right
from collections import Counter, defaultdict
import re

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from ..intelligence_sentence_reading import sentence_rows
from . import quotation_scope as marks, scholarly_context as cues
from .continuous_reading import sequences
from .report_wiki import ambiguous_forms, spelling_key

VERSION = "reported-passages-1"
UNCERTAIN = {"repeated_opener", "mixed_closers"}
OLD = {"quoted_before", "quote_continues", "unmatched_close", "nested"}
CONDITION = {"condition","negation","objection","revision","note"}


def paired(record):
    return bool(record["open"] and record["close"])


def line_scopes(rows, audit):
    """Reconcile the old one-way quote stack with completed pairs. Never modify old work."""
    starts = []
    ends = []
    for row in rows:
        first, last = row.proof["segments"][0],row.proof["segments"][-1]
        starts.append((first["page_number"],first["start"]))
        ends.append((last["page_number"],last["end"]))
    ensure(all(b<=a for b,a in zip(ends,starts[1:])), "line_order")
    flags = [set(row.flags)-OLD for row in rows]
    def find(mark):
        xy = tuple(mark[:2])
        i = bisect_right(starts,xy)-1
        ensure(i>=0 and xy<ends[i],"unlocated_mark")
        return i
    # Difference arrays avoid quadratic work on damaged, deeply nested text.
    changes = {k:Counter() for k in ("entered","leaves","ambiguous","nested")}
    def add(field,a,b):
        changes[field][a]+=1
        changes[field][b]-=1
    for record in audit["records"]:
        if not paired(record):
            i = find(record["open"] or record["close"])
            flags[i].update(record["flags"])
            continue
        a,b = find(record["open"]),find(record["close"])
        ensure(a<=b and rows[a].stream==rows[b].stream,"broken_interval")
        if UNCERTAIN.intersection(record["flags"]):
            add("ambiguous",a,b+1)
        else:
            add("entered",a+1,b+1)
            add("leaves",a,b)
        if "nested" in record["flags"]:
            add("nested",a,b+1)
    current = Counter()
    for i,labels in enumerate(flags):
        for field,events in changes.items():
            current[field]+=events[i]
            if current[field]:
                labels.add(field)
    return [sorted(s) for s in flags]


def risk_counts(rows, states):
    stats = Counter()
    for row,s in zip(rows,states,strict=True):
        carried = "quoted_before" in row.flags
        stats.update(lines=1, old=int(carried), bounded=int("entered" in s),
                     ambiguous=int("ambiguous" in s), local_open=int("unmatched_open" in s),
                     local_close=int("unmatched_close" in s))
        if carried:
            stats["old_bounded" if "entered" in s else
                  "old_ambiguous" if "ambiguous" in s else "old_unsubstantiated"]+=1
    return stats


class Axis:
    """A sequence stops at a heading or gap. Translate exact offsets to RevisionPage coordinates."""
    def __init__(self, book, pieces):
        self.book = book
        self.parts = []
        for x,y,n,a,b,_ in pieces:
            if self.parts and self.parts[-1][2]==n:
                self.parts[-1][1]=y
                self.parts[-1][4]=b
            else:
                self.parts.append([x,y,n,a,b])
        self.starts = [s[0] for s in self.parts]
        self.first = self.parts[0][2]
        self.text = "".join(book.pages[n-1].text[a:b] for _,_,n,a,b in self.parts)
        ensure(len(self.text)==self.parts[-1][1],"axis_loss")

    def offset(self, point):
        n,x,c = point
        i = n-self.first
        ensure(0<=i<len(self.parts),"outside_stream")
        start,_,p,a,b = self.parts[i]
        ensure(n==p and a<=x<b and self.text[start+x-a]==c,"moved_mark")
        return start+x-a

    def evidence(self, x, y):
        ensure(0<=x<y<=len(self.text),"outside_stream")
        left = bisect_right(self.starts,x)-1
        right = bisect_right(self.starts,y-1)
        proof = self.book.evidence([(n,a+max(0,x-l),a+min(y,r)-l)
                                    for l,r,n,a,_ in self.parts[left:right]])
        ensure("".join(self.book.verify(proof))==self.text[x:y],"span_changed")
        return proof


ZH = r"曾经指出|明确指出|指出|寫道|写道|说道|说过|說道|答道|回答道|回答|告诉我|回忆道|主张|认为|認為|说|說|问道|问"
EN = r"\b(?:argues?|contends?|writes?|wrote|reports?|states?|says?|said|replied|asked|told me)\b"
LEAD = re.compile(rf"(?P<verb>{ZH}|{EN})\s*(?P<sep>[:：,，])\s*\Z",re.I)
AFTER = re.compile(rf"\s*[,，—-]?\s*(?P<actor>[^。！？!?:：；;，,\n“”‘’]{{1,48}}?)(?P<verb>{ZH}|{EN})(?=[，,。；;.!！?？\s]|$)",re.I)
ACTOR = re.compile(r"(?:受访者|被访者|受訪者|访谈对象|调查对象|译者|編者|编者|本文|本书|我们|他们|她们|我|他|她|\b(?:i|we|he|she|they|the author|the respondent))\Z",re.I)
REPLY = re.compile(r"\s*[,，。；;.]?\s*(?:但(?:是)?|然而|不过|可是|相反|我(?:们)?(?:并不|不|并非)?(?:同意|赞同|反对|批评|质疑|反驳)|(?:but|however|yet)\b)",re.I)
HEDGE = re.compile(r"(?:(?:没有|从未|并未|未曾|不曾|并不|并非|未|不|没)|\b(?:never|not))\s*\Z",re.I)


class Names:
    """Match verified spellings only. A lexical match is not a verified speaker."""
    def __init__(self, entries):
        conflicts = ambiguous_forms(entries)
        self.tails = defaultdict(set)
        for item in entries.values():
            name = item["term"]
            if item["kind"]!="person" or not name or len(name)>100:
                continue
            self.tails[name[-1]].add((name,spelling_key(name) in conflicts))

    def suffix(self, prefix):
        if not prefix:
            return None
        hits = [(name,amb) for name,amb in self.tails.get(prefix[-1],()) if prefix.endswith(name) and
                not (name[0].isascii() and len(prefix)>len(name) and prefix[-len(name)-1].isascii()
                     and prefix[-len(name)-1].isalnum())]
        if hits:
            name,amb = max(hits,key=lambda item:len(item[0]))
            return len(name),"ambiguous_name" if amb or len(hits)>1 else "person_form"
        m = ACTOR.search(prefix)
        if m:
            return len(m.group()),"literal_role"
        return None


INDIRECT = re.compile(r"(?:对|向|给|跟|问|听|让|讓|據|据|為|为|和|与|與|请|貴|叫|使|替|\b(?:to|with|for|and))\s*\Z",re.I)


def introductions(axis, start, end, names):
    left = max(0,start-145)
    before = axis.text[left:start]
    after = axis.text[end:end+160]
    m = LEAD.search(before)
    if m and not HEDGE.search(before[:m.start("verb")]):
        prefix = before[:m.start("verb")].rstrip()
        found = names.suffix(prefix)
        speaker = None
        kind = "predicate_only"
        if found:
            length,category = found
            a = len(prefix)-length
            if not INDIRECT.search(prefix[:a]):
                speaker = axis.evidence(left+a,left+len(prefix))
                kind = category
        yield dict(side="before",category=kind,speaker=speaker,
                   reporting=axis.evidence(left+m.start("verb"),left+m.end("verb")))
    m = AFTER.match(after)
    if m:
        name = m["actor"].strip()
        found = names.suffix(name)
        if found and found[0]==len(name):
            x = end+m.start("actor")+len(m["actor"])-len(m["actor"].lstrip())
            yield dict(side="after",category=found[1],speaker=axis.evidence(x,x+len(name)),
                       reporting=axis.evidence(end+m.start("verb"),end+m.end("verb")))


def components(axis, start, end, check):
    """A sentence and its trigger stay together. Neither establishes a logical relation."""
    for i,line in enumerate(sentence_rows([(1,axis.text[start:end])],max_chars=400)):
        if i%30==0:
            check()
        for k,x,y in cues.signals(line.text,start+line.start):
            kind = cues.ROLES[k]
            if kind in CONDITION:
                yield dict(kind=kind,trigger=axis.evidence(x,y),
                           clause=axis.evidence(start+line.start,start+line.end))
    outside = end+1
    tail = axis.text[outside:outside+400]
    m = REPLY.match(tail)
    if m:
        # A punctuation mark after a close belongs to the quote, not the response.
        offset = len(tail)-len(tail.lstrip("，,。；;. \n\r\t"))
        first = next(sentence_rows([(1,tail[offset:])],max_chars=400),None)
        if first and offset<m.end()<=offset+first.end:
            yield dict(kind="following",trigger=axis.evidence(outside+offset,outside+m.end()),
                       clause=axis.evidence(outside+offset,outside+offset+first.end))


def evidence(record):
    yield "opening",record["opening"]
    yield "closing",record["closing"]
    yield "passage",record["passage"]
    for frame in record["frames"]:
        if frame["speaker"]:
            yield "speaker",frame["speaker"]
        yield "reporting",frame["reporting"]
    for piece in record["signals"]:
        yield "trigger",piece["trigger"]
        yield piece["kind"],piece["clause"]


def extract(axis, mark, names, check):
    start,end = axis.offset(mark["open"]),axis.offset(mark["close"])+1
    ensure(start<end-1,"bad_pair")
    frames = list(introductions(axis,start,end,names))
    if not frames:
        return None
    signs = list(components(axis,start+1,end-1,check))
    flags = set(mark["flags"])
    if len(frames)>1:
        flags.add("multiple_frames")
    if any(f["category"]=="predicate_only" for f in frames):
        flags.add("unknown_speaker")
    if any(f["category"]=="ambiguous_name" for f in frames):
        flags.add("ambiguous_name")
    if not any(c.isalpha() for c in axis.text[start+1:end-1]):
        flags.add("no_words")
    record = dict(source=VERSION,edition=axis.book.source["edition"],state="machine_candidate",
                  opening=axis.evidence(start,start+1),closing=axis.evidence(end-1,end),
                  passage=axis.evidence(start,end),frames=frames,signals=signs,flags=sorted(flags),
                  speaker_verified=False,voice="未明",stance="未明",
                  approval="unreviewed",publication_eligible=False,retrieval_eligible=False)
    return dict(record,id=digest(record))


def passages(book, plan, run, audit, names, check, tally):
    ensure(audit["id"]==digest([marks.VERSION,book.snapshot,run,audit["records"]]),"changed_quote_map")
    streams = iter(sequences(book,plan,run,check))
    axis = None
    for i,mark in enumerate(sorted(audit["records"],key=lambda r:r["open"] or r["close"])):
        if not i%64:
            check()
        if not paired(mark):
            tally["single_marks"]+=1
            continue
        if UNCERTAIN.intersection(mark["flags"]):
            tally["pair_uncertain"]+=1
            continue
        if mark["close"][0]-mark["open"][0]>=100:
            tally["pair_too_long"]+=1
            continue
        while axis is None or mark["open"][0]>axis.parts[-1][2]:
            axis = Axis(book,next(streams))
        row = extract(axis,mark,names,check)
        if row is None:
            tally["pair_no_signal"]+=1
            continue
        tally["pair_report"]+=1
        yield row


def graph(book, reports, *, withdrawn=()):
    """Typed dependencies for private reading blocks. Never publish a speaker assertion."""
    nodes,proofs = [],{}
    for r in reports:
        ensure(r["id"]==digest({k:v for k,v in r.items() if k!="id"}) and r["source"]==VERSION and
               r["edition"]==book.source["edition"] and r["state"]=="machine_candidate" and
               r["approval"]=="unreviewed" and r["voice"]==r["stance"]=="未明" and
               not (r["speaker_verified"] or r["publication_eligible"] or r["retrieval_eligible"]),
               "changed_report")
        refs = []
        for _,p in evidence(r):
            book.verify(p)
            refs.append(p["id"])
            proofs[p["id"]] = p
        node = dict(id=r["id"],kind="reported_passage",edition=r["edition"],state=r["state"],
                    refs=list(dict.fromkeys(refs)),parents=[],voice="未明",retrieval_eligible=False,
                    publication_eligible=False)
        nodes.append(node)
        nodes.append(dict(id=digest([VERSION,r["id"],"wiki"]),about=r["id"],kind="wiki_block",
                          state="machine_draft",parents=[r["id"]],refs=[r["passage"]["id"]],
                          publication_eligible=False,retrieval_eligible=False))
    return ResearchLinks(nodes,proofs,withdrawn=withdrawn)


def compile_book(book, plan, atlas, names, check):
    ensure(atlas["snapshot"]==book.snapshot and atlas["plan"]==digest(plan),"changed_plan")
    stamps,records,stats = [],[],Counter()
    for run in atlas["runs"]:
        check()
        audit = marks.audit(book,plan,run,check)
        stamps.append(audit["id"])
        stats.update(markers=audit["counts"]["markers"],pairs=audit["counts"]["pairs"])
        for r in passages(book,plan,run,audit,names,check,stats):
            records.append(r)
            stats.update("match_"+f["category"] for f in r["frames"])
            stats.update("side_"+f["side"] for f in r["frames"])
            stats.update("cue_"+s["kind"] for s in r["signals"])
            stats.update(joined=int(len(r["passage"]["segments"])>1),
                         nested=int("nested" in r["flags"]),
                         multiple_sentences=int(len(list(sentence_rows([(1,"".join(book.verify(r["passage"]))[1:-1])],
                                                                      max_chars=400)))>1))
    ensure(stats["pairs"]==sum(stats["pair_"+k] for k in ("report","no_signal","too_long","uncertain"))
           and stats["markers"]==stats["pairs"]*2+stats["single_marks"],"quote_loss")
    return dict(version=VERSION,snapshot=book.snapshot,atlas=digest(atlas),marks=digest(stamps),
                counts=dict(stats),reports=records)

"""On-demand comparisons from verified source words, independent of a target's draft coverage.

Inputs are scoped EditionReview objects and immutable scholarly_context guides. Rebuild on each
request. An alias identifies a catalogue object; it does not prove meaning, agreement or influence.
"""
from collections import defaultdict, deque
from dataclasses import dataclass

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from ..retrieval import scholarly_context as ctx
from ..retrieval.report_wiki import ambiguous_forms, spelling_key
from .book_review import ROLES

VERSION = "comparison-by-term-4"
SIGNALS = dict(definition="界定",condition="限定",negation="否定",objection="批评或反例",
               revision="修正",reported="引语或转述",speaker="发言者",method="方法材料",note="注释")
PRIORITY = ("definition","revision","objection","condition","method","reported","note","speaker","negation")


def vocabulary_keys(index):
    """Never expand ambiguous names or merge objects on the strength of the same title."""
    conflicts = ambiguous_forms(index.entries)
    from ..query_lexicon.normalization import normalize_term
    identities = defaultdict(set)
    for row in index.entries.values():
        identities[normalize_term(row["term"])].add((row["kind"],row["target"]))
    groups = {}
    for key,row in index.entries.items():
        ensure(row["trust"] in ("authoritative","verified") and key==row["key"],"untrusted_entry")
        word = spelling_key(row["term"])
        ambiguous = word in conflicts or len(identities[normalize_term(word)])!=1
        if row.get("role")=="search_variant":
            continue
        groups[key] = ("literal", word) if ambiguous else ("object", row["kind"], row["target"])
    return groups


@dataclass(frozen=True)
class Occurrence:
    key: str
    page: int
    left: int
    right: int
    row: list


@dataclass(frozen=True)
class Seed:
    unit: str
    part: dict
    hit: Occurrence


class Intervals:
    """Map arbitrary excerpts back to the sentences read on this exact revision."""
    def __init__(self,book,records,disputed,check):
        self.sentences = defaultdict(list)
        self.excluded = defaultdict(list)
        self.held = set()
        blocked = set(disputed)
        seen = set()
        alerts = {c["id"] for r in records for c in r["coverage"] if c["state"]=="原文异常"}
        for record in records:
            check()
            for ref in record["context"]:
                mid = ref["id"]
                if mid in seen:
                    continue
                book.verify(ref)
                seen.add(mid)
                hold = mid in blocked or mid in alerts
                if hold:
                    self.held.add(mid)
                for s in ref["segments"]:
                    n,a,b = s["page_number"],s["start"],s["end"]
                    self.sentences[n].append((a,b,ref))
                    if hold:
                        self.excluded[n].append((a,b))
        ensure(blocked<=seen,"missing_layout_case")

    def open_range(self,n,a,b):
        return not any(a<end and start<b for start,end in self.excluded.get(n,()))

    def allows(self,ref):
        return all(self.open_range(s["page_number"],s["start"],s["end"]) for s in ref["segments"])

    def dependencies(self,ref):
        for s in ref["segments"]:
            yield s["page_id"]
            for start,end,original in self.sentences.get(s["page_number"],()):
                if start<s["end"] and s["start"]<end:
                    yield original["id"]


def disputed_for(policy,ed,records):
    """Only inspect the supplied edition. Include unquoted context flagged by layout review."""
    local = {r["id"] for p in records for r in p["context"]}
    required = set(policy["by_edition"].get(ed,()))
    ensure(required<=local and required<=policy["contexts"].keys(),"different_disputes")
    return local & policy["contexts"].keys()


def readings(view,records,intervals):
    parents,uses = {},[]
    for record in records:
        exclude = any(not intervals.allows(ref) for ref in record["context"])
        for entry in record["entries"]:
            uid = entry["unit"]["id"]
            if uid not in view.entries:
                continue
            ensure(view.entries[uid]==entry and uid not in parents,"wrong_reading")
            parents[uid] = record
            if not exclude:
                uses.extend((uid,p) for p in entry["selected"])
    ensure(parents.keys()==view.entries.keys(),"lost_reading")
    return parents,uses


class Edition:
    """Keep only the active edition. Select seeds by containment, never by a model's wording."""
    def __init__(self, view, records, guide, index, works, check, *, disputed=()):
        groups = vocabulary_keys(index)
        book = view.book
        ensure(guide["classification"]=="navigation_only" and guide["protocol"]==ctx.PROTOCOL
               and guide["source"]==book.source and guide["snapshot"]==book.snapshot
               and guide["lexicon"]==index.fingerprint, "stale_mentions")
        self.view, self.index, self.book = view,index,book
        self.mentions = defaultdict(list)
        self.seeds = defaultdict(list)
        coverage = defaultdict(list)
        self.intervals = Intervals(book,records,disputed,check)
        self.parents,uses = readings(view,records,self.intervals)
        self.uses,self.guide = uses,guide
        for uid,part in uses:
            check()
            view.book.verify(part["ref"])
            for seg in part["ref"]["segments"]:
                coverage[seg["page_number"]].append((seg["start"],seg["end"],uid,part))
        seen, mentions = set(),0
        previous = 0
        for number,pid,checksum,rows in guide["pages"]:
            check()
            ensure(previous<number<=len(book.pages),"page_order")
            previous = number
            page = book.pages[number-1]
            ensure((pid,checksum)==(page.key,page.checksum),"different_page")
            for row in rows:
                for key,left,right in row[3]:
                    mentions += 1
                    word = index.entries[key]
                    if key not in groups or (word["kind"]=="work" and word["target"] not in works):
                        continue
                    group = groups[key]
                    identity = group,number,left,right
                    if identity in seen:
                        continue
                    seen.add(identity)
                    hit = Occurrence(key,number,left,right,row)
                    self.mentions[group].append(hit)
                    for a,b,uid,part in coverage[number]:
                        if a<=left and right<=b:
                            self.seeds[group].append(Seed(uid,part,hit))
        ensure(mentions==guide["counts"].get("mentions",0),"lost_terms")

    def available(self,group):
        for hit in self.mentions.get(group,()):
            a,b,_,forms = hit.row
            # verify_row extends the displayed excerpt to cover words straddling its end.
            end = max([b,*(y for _,_,y in forms)])
            if self.intervals.open_range(hit.page,a,end):
                yield hit

    def verify(self, hit):
        page = self.book.pages[hit.page-1]
        start,end = ctx.verify_row(page.text,hit.row,self.index.entries)
        ensure([hit.key,hit.left,hit.right] in hit.row[3],"unknown_position")
        word = self.book.evidence([(hit.page,hit.left,hit.right)])
        line = self.book.evidence([(hit.page,start,end)])
        ensure(spelling_key(self.book.verify(word)[0])==spelling_key(self.index.entries[hit.key]["term"]),
               "word_changed")
        return word,line

    def text(self, hit):
        return self.book.pages[hit.page-1].text[hit.left:hit.right]


def quotation(query):
    """Explicit literal mode. Preserve punctuation, case, spelling and internal spaces."""
    if len(query)>=2 and (query[0],query[-1]) in (("“","”"),("「","」"),('"','"')):
        phrase = query[1:-1]
        ensure(bool(phrase.strip()),"empty_quote")
        return phrase
    return None


def contains(ref,part):
    return all(any(s["page_id"]==p["page_id"] and s["start"]<=p["start"] and p["end"]<=s["end"]
                   for s in ref["segments"]) for p in part["segments"])


class Quoted:
    """Independent of the vocabulary and derived context index. No word-boundary assumptions."""
    def __init__(self,view,records,*,disputed=(),check=lambda:None):
        self.view,self.book,self.index = view,view.book,None
        self.intervals = Intervals(view.book,records,disputed,check)
        self.parents,self.uses = readings(view,records,self.intervals)

    def text(self,ref):
        return "".join(self.book.verify(ref))

    def verify(self,ref):
        self.book.verify(ref)
        # An excerpt is local context, not a syntactic sentence or a claim.
        parts = ref["segments"]
        spans = []
        for i,s in enumerate(parts):
            n = s["page_number"]
            page = self.book.pages[n-1]
            a = max(0,s["start"]-90) if i==0 else s["start"]
            b = min(len(page.text),s["end"]+90) if i+1==len(parts) else s["end"]
            spans.append((n,a,b))
        excerpt = self.book.evidence(spans)
        # Preserve a clean exact match when the optional surrounding text is disputed.
        return ref,excerpt if self.intervals.allows(excerpt) else ref


def quoted_matches(left,right,phrase,check):
    from ..retrieval.continuous_notes import narrow
    def stream(source,target):
        seeds = []
        for uid,part in source.uses:
            check()
            text = source.text(part["ref"])
            start = text.find(phrase)
            while start>=0:
                match = narrow(source.book,part["ref"],start,start+len(phrase))
                if consecutive(match,source.book):
                    seeds.append(Seed(uid,part,match))
                start = text.find(phrase,start+1)
        if seeds:
            for hit in target.book.literal(phrase,check):
                if not target.intervals.allows(hit):
                    continue
                for seed in seeds:
                    check()
                    yield source,target,("exact",digest(phrase)),seed,hit
    ensure(phrase.strip() and isinstance(left,Quoted) and isinstance(right,Quoted),"invalid_phrase")
    streams = deque(stream(a,b) for a,b in directions(left,right))
    while streams:
        rows = streams.popleft()
        item = next(rows,None)
        if item:
            yield item
            streams.append(rows)


def consecutive(ref,book):
    for a,b in zip(ref["segments"],ref["segments"][1:]):
        if (a["page_number"]+1!=b["page_number"] or b["start"] or
                a["end"]!=len(book.pages[a["page_number"]-1].text)):
            return False
    return True


def directions(left,right):
    ensure(left.book.source["edition"]!=right.book.source["edition"] and
           (left.index is right.index or left.index and right.index and
            left.index.fingerprint==right.index.fingerprint),"different_scope")
    return ((left,right),(right,left))


def priority(hit):
    kinds = {ctx.ROLES[n] for n,a,b in hit.row[2] if b<=hit.left or a>=hit.right}
    return next((i for i,key in enumerate(PRIORITY) if key in kinds),len(PRIORITY))


def matches(left,right,query,check):
    """Interleave distinct readings and directions. No cross-product is stored or truncated."""
    queues = []
    for source,target in directions(left,right):
        queue = deque()
        queues.append(queue)
        keys = source.seeds.keys() & target.mentions.keys()
        for group in sorted(keys,key=lambda g:(g[0]=="literal",len(target.mentions[g]),g)):
            check()
            origins = source.seeds[group]
            hits = sorted(target.available(group),key=priority)
            # Filter by the displayed words, without using a question or interpretation as evidence.
            if query:
                selected = [hit for hit in hits if query in target.text(hit) or
                            query in target.book.pages[hit.page-1].text[hit.row[0]:hit.row[1]]]
            for seed in origins:
                choices = hits if not query or query in source.text(seed.hit) or (
                    query in "".join(source.book.verify(seed.part["ref"]))) else selected
                if choices:
                    queue.append((source,target,group,seed,iter(choices)))
    while any(queues):
        for queue in queues:
            if not queue:
                continue
            check()
            source,target,group,seed,pending = queue.popleft()
            hit = next(pending,None)
            if hit is not None:
                yield source,target,group,seed,hit
                queue.append((source,target,group,seed,pending))


def dependencies(book):
    return [book.snapshot]+[book.source[k] for k in ("work","edition","asset","rev","revision","scope")]


def reading_node(source,seed):
    """Retain the same full input dependencies for within-book and two-edition paths."""
    unit = source.view.entries[seed.unit]["unit"]
    original = source.parents[seed.unit]
    evidence = [p["ref"] for p in unit["evidence"]] + list(original["context"])
    for ref in evidence:
        source.book.verify(ref)
    upstream = [unit[k] for k in ("initial","initial_response","retry_of") if unit.get(k)]
    return dict(id=seed.unit,kind="reading",state="machine_candidate",
                refs=list(dict.fromkeys(dependencies(source.book)+[original["id"],unit["input"],unit["response"],
                      unit["model"]]+upstream+[ref["id"] for ref in evidence])))


def bind(source,target,group,seed,hit,*,withdrawn=(),excerpt=None):
    """Recheck a single path in both editions. Each candidate keeps its own grounds and limits."""
    directions(source,target)
    literal = isinstance(source,Quoted)
    if literal:
        phrase = source.text(seed.hit)
        ensure(isinstance(target,Quoted) and group==("exact",digest(phrase)) and
               (seed.unit,seed.part) in source.uses and target.text(hit)==phrase and
               consecutive(seed.hit,source.book) and consecutive(hit,target.book),"wrong_quote")
    else:
        ensure(seed in source.seeds.get(group,()) and hit in target.mentions.get(group,()),"wrong_pair")
    left,_ = source.verify(seed.hit)
    right,line = target.verify(hit)
    if excerpt is not None:
        # The proximity route shows a full printed row rather than the literal preview.
        ensure(literal and contains(excerpt,right),"outside_excerpt")
        target.book.verify(excerpt)
        line = excerpt
    ensure(target.intervals.allows(line) and target.intervals.allows(right),"disputed_target")
    basis = seed.part["ref"]
    role = seed.part["role"]
    ensure(contains(basis,left),"outside_clause")
    src = reading_node(source,seed)
    alias = spelling_key(source.text(seed.hit))!=spelling_key(target.text(hit))
    ensure(not alias or group[0]=="object","ambiguous_alias")
    a,b = source.book.source,target.book.source
    where = "edition" if a["work"]==b["work"] else "across"
    src["refs"] = list(dict.fromkeys([*src["refs"],*(s["page_id"] for ref in
                                  source.parents[seed.unit]["context"] for s in ref["segments"])]))
    origin = dict(id=digest([VERSION,"mention",right["id"],line["id"]]),kind="mention",
                  state="machine_candidate",refs=list(dict.fromkeys([*dependencies(target.book),
                     right["id"],line["id"],*target.intervals.dependencies(line)])))
    node = dict(kind="reading_comparison",protocol=VERSION,state="machine_candidate",
                parents=[src["id"],origin["id"]],refs=list(dict.fromkeys([basis["id"],left["id"],
                     right["id"],line["id"]]+([] if literal else [source.index.fingerprint]))),
                subject=seed.unit,target=line["id"],direction=where,role=role,group=group,
                alias=alias,approval="unreviewed",meaning="unverified",speaker_verified=False,
                publication_eligible=False,retrieval_eligible=False)
    node = dict(node,id=digest(node))
    records = [src,origin,node]
    graph = ResearchLinks(records,{ref for r in records for ref in r["refs"]},withdrawn=withdrawn)
    if node["id"] not in graph.nodes:
        return None
    return graph,node,(left,right,line)


def card(source,target,group,seed,hit,titles):
    _,node,(left,right,line) = bind(source,target,group,seed,hit)
    a,b = source.book.source,target.book.source
    u = source.view.entries[seed.unit]["unit"]
    first,second = source.text(seed.hit),target.text(hit)
    relation = ("逐字相同" if group[0]=="exact" else "同形多义待辨" if group[0]=="literal"
                else "词表异名" if node["alias"] else "同一写法")
    label = "同一作品的两个版本" if node["direction"]=="edition" else "跨书对读"
    if group[0]=="exact":
        cues = "按原字匹配。相邻文字供核查，跨页时请确认行文连续。"
    else:
        names = "、".join(SIGNALS[ctx.ROLES[n]] for n,a1,b1 in hit.row[2]
                         if b1<=hit.left or a1>=hit.right)
        cues = "附近有"+names+"措辞，请核对作用。" if names else "此处仅有词语线索。"
    message = (f'出发稿拟问　{u["question"]}\n待核释义　{u["statement"]}\n'
               f'范围　{u["scope"].strip() or "原稿未写明"}\n'
               f'“{first}”位于拟作{ROLES[seed.part["role"]]}的选段。另一版写作“{second}”。{cues}\n'
               '请分别核对两处发言者、词义和适用条件。词语联系无法证明引用或思想承继。')
    points = []
    seen = set()
    def add(book,ref,role):
        if ref["id"] not in seen:
            points.append((book,ref,role))
            seen.add(ref["id"])
    add(source.book,seed.part["ref"],"甲 · 出发选段 · "+ROLES[seed.part["role"]])
    add(source.book,seed.part["parent"],"甲 · 所在原句")
    add(target.book,line,"乙 · 待查原文")
    add(source.book,left,"甲 · 词语位置")
    add(target.book,right,"乙 · 词语位置")
    for part in source.view.entries[seed.unit]["selected"]:
        add(source.book,part["ref"],"甲 · 同稿其他选段 · "+ROLES[part["role"]])
    return dict(id=node["id"],title=f'甲《{titles[a["work"]]}》　乙《{titles[b["work"]]}》',
                kind=f'{label} · {relation} · {first} / {second}',text=message,evidence=points)

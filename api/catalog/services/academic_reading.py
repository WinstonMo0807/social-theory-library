"""Ordered reading and exhaustive literal review over authorized, immutable STL pages.

No page text is duplicated in a plan. A cross-page match describes physical
adjacency only. Verifying discourse continuity is a separate editorial task.
"""
from array import array
from collections import defaultdict
from dataclasses import dataclass
import re

from .knowledge_sources import digest, current_structure
from .intelligence_chapters import observed_boundaries

PLAN = "d2-ordered-2"
STOP = re.compile(r'[。！？!?][”」』’）]*|[.](?=\s)|\n[ \t]*\n')


def ensure(condition, code):
    if not condition:
        raise ValueError(code)


@dataclass(frozen=True)
class Page:
    number: int
    key: str
    label: str
    text: str
    checksum: str


class Volume:
    def __init__(self, source, pages, headings):
        self.source = source
        self.pages = tuple(pages)
        ensure(self.pages and len(self.pages) == source["pages"], "incomplete_pages")
        for n, page in enumerate(self.pages, 1):
            ensure(page.number == n and digest(page.text) == page.checksum, "page_integrity")
        self.headings = sorted(headings, key=lambda h: (h["page"], h["start"], h["order"]))
        for h in self.headings:
            ensure(1 <= h["page"] <= len(self.pages) and
                   0 <= h["start"] < len(self.pages[h["page"]-1].text), "heading_outside_page")
        self.snapshot = digest([source, [(p.key, p.label, p.checksum) for p in self.pages], self.headings])

    def evidence(self, spans):
        """Page IDs and revision coordinates survive changes to model, chunk or heading."""
        segments, previous = [], (0, 0)
        for n, a, b in spans:
            ensure(all(type(i) is int for i in (n, a, b)) and 1 <= n <= len(self.pages), "bad_page")
            page = self.pages[n-1]
            ensure(previous <= (n, a) and 0 <= a < b <= len(page.text), "bad_interval")
            segments.append(dict(page_id=page.key, page_number=n, printed_label=page.label,
                                 start=a, end=b, content_hash=digest(page.text[a:b])))
            previous = (n, b)
        ensure(0 < len(segments) <= 100, "bad_segment_count")
        ref = {k:self.source[k] for k in ("work", "edition", "asset", "rev", "revision")}
        ref["segments"] = segments
        ref["id"] = digest([ref["rev"], [(s["page_id"],s["start"],s["end"],s["content_hash"])
                                         for s in segments]])
        return ref

    def verify(self, ref):
        spans = [(s["page_number"], s["start"], s["end"]) for s in ref["segments"]]
        ensure(self.evidence(spans) == ref, "evidence_changed")
        return [self.pages[n-1].text[a:b] for n, a, b in spans]

    def windows(self, width=780):
        """Boundaries never straddle a chapter or an empty page. Preserve all codepoints."""
        ensure(type(width) is int and width >= 32, "bad_width")
        cuts = {}
        for h in self.headings:
            cuts.setdefault(h["page"], {})[h["start"]] = h["id"]
        group, spans, size = None, [], 0
        for p in self.pages:
            if not p.text.strip():
                if spans:
                    yield group, spans
                spans, size = [], 0
                continue
            boundaries = cuts.get(p.number, {})
            edges = sorted({0, len(p.text), *boundaries})
            for left, right in zip(edges, edges[1:]):
                if left in boundaries:
                    if spans:
                        yield group, spans
                    group, spans, size = boundaries[left], [], 0
                while left < right:
                    end = min(right, left + width - size)
                    if end < right:
                        end = max((m.end() for m in STOP.finditer(p.text, left, end)
                                   if size + m.end()-left >= width//2), default=end)
                    spans.append((p.number, left, end))
                    size += end-left
                    left = end
                    if end < right or size == width or len(spans) == 32:
                        yield group, spans
                        spans, size = [], 0
        if spans:
            yield group, spans

    def plan(self, guard, width=780):
        parts, expected = [], [0]*len(self.pages)
        for i, (group, spans) in enumerate(self.windows(width)):
            if i % 128 == 0:
                guard()
            proof = self.evidence(spans)
            self.verify(proof)
            for n,a,b in spans:
                ensure(expected[n-1] == a, "overlap_or_gap")
                expected[n-1] = b
            parts.append(dict(group=group, ranges=[list(s) for s in spans], proof=proof["id"]))
        ensure(all(k == len(p.text) or (k == 0 and not p.text.strip())
                   for k,p in zip(expected, self.pages)), "coverage_gap")
        return dict(version=PLAN, snapshot=self.snapshot, width=width, source=self.source,
                    headings=self.headings, parts=parts,
                    blank=[p.number for p in self.pages if not p.text.strip()],
                    characters=sum(len("".join(p.text.split())) for p in self.pages))

    def literal(self, query, guard, *, spacing="exact"):
        """All overlapping hits, including across consecutive non-empty physical pages."""
        ensure(spacing in ("exact", "ignore_space") and isinstance(query, str)
               and query.strip() and len(query)<=4096, "bad_query")
        needle = "".join(query.split()) if spacing == "ignore_space" else query
        tail, coords = "", []
        for p in self.pages:
            if p.number%32 == 1:
                guard()
            if not p.text.strip():
                tail, coords = "", []
                continue
            if spacing == "ignore_space":
                positions = array("I", (i for i,c in enumerate(p.text) if not c.isspace()))
                current = "".join(p.text.split())
            else:
                current, positions = p.text, range(len(p.text))
            buf = tail + current
            where = coords + [(p.number, i) for i in positions]
            start = buf.find(needle)
            while start >= 0:
                finish = start+len(needle)-1
                n, a = where[start]
                last, z = where[finish]
                if last-n >= 100:
                    raise ValueError("span_limit")
                ref = self.evidence([(j,a if j==n else 0,z+1 if j==last else len(self.pages[j-1].text))
                                     for j in range(n,last+1)])
                exact = "".join(self.verify(ref))
                ensure((exact if spacing=="exact" else "".join(exact.split())) == needle, "literal_mismatch")
                yield ref
                start = buf.find(needle,start+1)
            cut = max(0,len(buf)-len(needle)+1)
            tail, coords = buf[cut:], where[cut:]


def authorized_volume(item, statuses, guard, *, raw_only=False):
    from catalog.services.discovery_sources import source_queryset, edition_revision
    from catalog.models import DocumentNodeSegment

    guard()
    edition = source_queryset("edition", statuses).select_related(
        "active_catalog_revision__reader_asset","active_catalog_revision__document_revision"
    ).get(pk=item["edition"])
    publication = edition.active_catalog_revision
    revision, asset = publication.document_revision, publication.reader_asset
    stamp = edition_revision(publication.pk, revision.pk, revision.text_checksum, asset.access_status)
    ensure(stamp == item["revision"] and item["scope"] == f"edition:{edition.pk}:{stamp}", "withdrawn_or_revised")
    ensure(str(edition.work_id)==item["work"] and str(asset.pk)==item["asset"] and
           str(revision.pk)==item["rev"] and revision.asset_id==asset.pk and revision.is_active
           and asset.access_status==item["access"] and item["access"] in statuses, "scope_mismatch")
    source = {k:item[k] for k in ("work","edition","asset","rev","revision","scope","access")}
    source.update(pages=asset.page_count, asset_hash=asset.sha256, text_hash=revision.text_checksum)
    if not raw_only:
        structure = current_structure(revision)
        ensure(structure is not None, "missing_structure")
        source.update(structure=str(structure.pk), structure_hash=structure.input_hash,
                      structure_status=structure.coverage.get("structure_status","unknown"),
                      unresolved=len(structure.coverage.get("unmapped_headings") or []))
    pages = []
    qs = revision.page_snapshots.order_by("page_number").values_list(
        "page_number","pk","printed_label","text","content_hash")
    for n,pk,label,text,checksum in qs.iterator(chunk_size=64):
        if n%64 == 1:
            guard()
        pages.append(Page(n,str(pk),label,text,checksum))
    if raw_only:
        guard()
        return Volume(source, pages, [])
    headings = []
    rows = DocumentNodeSegment.objects.filter(node__structure=structure, order=0,
        page__document_revision=revision, node__kind__in=["chapter","part","section","appendix",
        "preface","references"]).values_list("page__page_number","start","node_id","node__kind",
        "node__order","node__title","node__parent_id")
    for n,start,key,kind,order,title,parent in rows:
        headings.append(dict(page=n,start=start,id=str(key),kind=kind,order=order,title=title,
                             parent=str(parent) if parent else None))
    if not headings:
        for i, ((n,start), meta) in enumerate(observed_boundaries([(p.number,p.text) for p in pages]).items()):
            headings.append(dict(page=n,start=start,id=digest([source["rev"],n,start]),kind="observed",
                                 order=i,title=meta["title"],parent=None))
    if not headings:
        headings = provisional_openings(pages)
    guard()
    return Volume(source, pages, headings)


_MARK = re.compile(r"^\s*(第\s*([零〇一二三四五六七八九十百千两\d\s]{1,10})\s*章)([^\n]{0,45})(?:\n|$)")


def provisional_openings(pages):
    """One provisional boundary per repeated numbered running head, never certify an opening.

    A contents entry on its own is insufficient. Suppress ambiguous restarts or
    isolated clusters. All raw header occurrences stay searchable in the pages.
    """
    marks = defaultdict(list)
    for page in pages:
        hit = _MARK.match(page.text)
        if not hit:
            continue
        label = "".join(hit[1].split())
        suffix = re.sub(r"[|｜\s\d·—-]+$", "", hit[3]).strip()
        if re.search("[。！？；…]",suffix) or not suffix or "章" in suffix:
            continue
        marks[label].append((page,hit.start(1),hit[1]+suffix))
    chosen = []
    for label, rows in marks.items():
        runs = []
        for row in rows:
            if not runs or row[0].number - runs[-1][-1][0].number > 6:
                runs.append([])
            runs[-1].append(row)
        credible = [run for run in runs if len(run)>=3]
        if len(credible)!=1:
            continue
        run, = credible
        page,start,title = run[0]
        chosen.append(dict(id=digest([page.key,start,label]),page=page.number,start=start,
                           kind="provisional",title=title,parent=None,corroboration=[r[0].number for r in run]))
    if len(chosen)<2:
        return []
    chosen.sort(key=lambda h:h["page"])
    if any(max(a["corroboration"])>=b["page"] for a,b in zip(chosen,chosen[1:])):
        return []
    return [dict(h,order=i) for i,h in enumerate(chosen)]


def leaf_coverage(book, plan, guard):
    """Map every stored paragraph/table/footnote back to all intersecting reading windows."""
    from catalog.models import DocumentNode, DocumentNodeSegment

    ensure(book.snapshot==plan["snapshot"], "wrong_plan")
    windows=defaultdict(list)
    for i,part in enumerate(plan["parts"]):
        for page,a,b in part["ranges"]:
            windows[page].append((a,b,i))
    nodes=DocumentNode.objects.filter(structure_id=book.source["structure"],
             document_revision_id=book.source["rev"],kind__in=("paragraph","footnote","table","unresolved"))
    positions=DocumentNodeSegment.objects.filter(node__in=nodes).order_by("node__order","order").values_list(
        "node__order","page__page_number","page_id","start","end","content_hash")
    links={}
    for count,(order,n,page_id,a,b,checksum) in enumerate(positions.iterator(chunk_size=1024)):
        if count%1024==0:
            guard()
        ensure(1<=n<=len(book.pages), "foreign_page")
        page=book.pages[n-1]
        ensure(str(page_id)==page.key and 0<=a<b<=len(page.text)
               and digest(page.text[a:b])==checksum, "leaf_changed")
        covered=0
        selected=links.setdefault(order,set())
        for left,right,i in windows[n]:
            overlap=min(right,b)-max(left,a)
            if overlap>0:
                covered+=overlap
                selected.add(i)
        ensure(covered==b-a or not page.text.strip(),"leaf_not_readable")
    ensure(len(links)==nodes.count(),"leaf_missing_segments")
    return dict(snapshot=book.snapshot,plan=digest(plan),by_order=[[k,sorted(v)] for k,v in links.items()])


def leaf_states(coverage, plan, readings):
    """A successful scan alone never promotes a paragraph to 'read'."""
    ensure(coverage["snapshot"]==plan["snapshot"] and coverage["plan"]==digest(plan), "stale_coverage")
    for i,result in readings.items():
        ensure(type(i) is int and 0<=i<len(plan["parts"]) and
               result["proof"]==plan["parts"][i]["proof"],"stale_reading")
    for order,windows in coverage["by_order"]:
        states=[readings.get(i,{}).get("status","尚未处理") for i in windows]
        if not windows:
            yield order,"原文异常"
        elif "尚未处理" in states:
            yield order,"尚未处理"
        elif "原文异常" in states or "待补读" in states:
            yield order,"待补读"
        else:
            # Whole-window claims cannot be attributed to every constituent paragraph.
            yield order,"已读待逐段核引" if "有成果" in states else "已读仅语境" if "仅语境" in states else "已读无成果"


def iter_literals(book, queries, guard):
    """Single ordered sweep for a set of equal-width exact queries, with overlaps."""
    widths={len(q) for q in queries.values()}
    ensure(len(widths)==1 and 1<=min(widths)<=100 and 1<=len(queries)<=256,"inventory_width")
    width=widths.pop()
    lookup={q:k for k,q in queries.items()}
    ensure(len(lookup)==len(queries) and all(q.strip() for q in lookup),"repeated_or_empty")
    tail, positions = "", []
    for page in book.pages:
        if page.number%32==1:
            guard()
        if not page.text.strip():
            tail,positions="",[]
            continue
        text=tail+page.text
        coords=positions+[(page.number,i) for i in range(len(page.text))]
        for start in range(len(text)-width+1):
            key=lookup.get(text[start:start+width])
            if key is None:
                continue
            first,a=coords[start]
            last,b=coords[start+width-1]
            proof=book.evidence([(n,a if n==first else 0,b+1 if n==last else len(book.pages[n-1].text))
                                 for n in range(first,last+1)])
            ensure("".join(book.verify(proof))==queries[key],"broken_quotation")
            yield key, proof
        keep=max(0,len(text)-width+1)
        tail,positions=text[keep:],coords[keep:]


def literal_inventory(book, queries, guard):
    matches={key:[] for key in queries}
    for key, proof in iter_literals(book,queries,guard):
        matches[key].append(proof)
    return matches

"""Staff-only backlinks from a verified selection, independent of retrieval window boundaries."""
from collections import defaultdict
from copy import deepcopy

from ..academic_reading import Volume, ensure
from ..academic_wiki import page_link
from ..retrieval.reading_routes import source_ids
from .result_readings import ResultReadings
from .unseen_sources import union

VERSION = "selection-readings-1"


def _ranges(book,proof):
    groups = defaultdict(list)
    for segment in proof["segments"]:
        groups[segment["page_number"]].append((segment["start"],segment["end"]))
    return [(n,a,b) for n,parts in sorted(groups.items()) for a,b in union(parts,len(book.pages[n-1].text))]


def _match(book,selected,original):
    """Compare physical ranges. A partial overlap locates the excerpt, but cannot replace it."""
    coverage = []
    i = j = 0
    while i<len(selected) and j<len(original):
        n,a,b = selected[i]
        m,c,d = original[j]
        if n==m and max(a,c)<min(b,d):
            coverage.append((n,max(a,c),min(b,d)))
        if (n,b)<=(m,d):
            i += 1
        if (m,d)<=(n,b):
            j += 1
    if not any(book.pages[n-1].text[a:b].strip() for n,a,b in coverage):
        return None
    kind = ("same_range" if original==selected else "contains_excerpt" if coverage==original
            else "inside_excerpt" if coverage==selected else "partial")
    # Highlights have no citation identity. Two discontiguous selections can intersect
    # in more fragments than the maximum segment count of a single evidence object.
    return dict(relation=kind,overlap=[book.evidence([part])["segments"][0] for part in coverage])


def _links(proof):
    return [page_link(dict(proof,segments=[s])) for s in proof["segments"]]


class SelectionReadings(ResultReadings):
    """Use a current authorized Volume, scoped BookCandidates view and matching BookKnowledge.

    No user-provided page text, draft prose, cross-reference or model output is used for matching.
    The bound volume must be supplied by the service, never deserialized from a request.
    """
    def __init__(self,user,generation,view,knowledge,check):
        super().__init__(user,generation,view,knowledge,check)
        self.by_page = defaultdict(set)
        for n,pid in enumerate(self.by_excerpt):
            if n%128==0:
                check()
            proof = view.positions[pid]["proof"]
            for s in proof["segments"]:
                self.by_page[proof["edition"],s["page_id"]].add(pid)

    def lookup(self,book,selection):
        return self.lookup_many(book,[selection])[0]

    def lookup_many(self,book,selections):
        """Batch selected spans from one edition. Responses share a recheck, never a hit list."""
        ensure(self._scope()==self.authority,"changed_access")
        ed = book.source["edition"]
        ensure(ed in self.view.scope and book.source["revision"]==self.view.scope[ed],"outside_scope")
        ensure(isinstance(selections,(list,tuple)) and 1<=len(selections)<=64,"batch_limit")
        withheld = self.view.readings.sync()[1]
        ready,requests,seeds,units = {},[],set(),set()
        for selection in selections:
            self.check()
            ensure(any(text.strip() for text in book.verify(selection)),"empty_selection")
            ensure(not withheld.intersection(source_ids(selection)),"withdrawn_selection")
            spans = _ranges(book,selection)
            candidates = {pid for s in selection["segments"]
                          for pid in self.by_page.get((ed,s["page_id"]),())}
            matches,selected = {},set()
            for pid in sorted(candidates):
                if pid not in ready:
                    ref = self.view.positions[pid]["proof"]
                    book.verify(ref)
                    ready[pid] = _ranges(book,ref)
                match = _match(book,spans,ready[pid])
                if match is not None:
                    matches[pid] = match
                    selected.update(self.by_excerpt[pid])
            seeds.update(matches)
            units.update(selected)
            requests.append((selection,matches,selected))
        # Verify all windows for every related piece (including limits and counterevidence).
        # Empty hits here ensure that a selected fragment is never labelled a whole search hit.
        material = self._material({},sorted(units),seeds)
        bound = {r["unit"]:r for r in material["units"]}
        refs = material["originals"]
        ensure(bound.keys()==units and seeds<=refs.keys(),"missing_readings")
        for ref in refs.values():
            book.verify(ref)
        outputs = []
        for selection,matches,selected in requests:
            self.check()
            visible,rows = set(),[]
            for uid in sorted(selected):
                item = bound[uid]
                uses = [dict(excerpt=v["excerpt"],role=v["role"],selected=v["excerpt"] in matches)
                        for v in item["evidence"]]
                ensure(any(u["selected"] for u in uses),"unrelated_draft")
                visible.update(v["excerpt"] for v in uses)
                rows.append(dict(item,evidence=uses))
            outputs.append(dict(version=VERSION,selection=deepcopy(selection),return_pages=_links(selection),
                                matches=matches,units=rows,originals={p:deepcopy(refs[p]) for p in sorted(visible)},
                                pages={p:_links(refs[p]) for p in sorted(visible)},publication=False,
                                academic_acceptance=None))
        ensure(self._scope()==self.authority,"changed_access")
        return outputs


class _Pages:
    """Sparse zero-based page access, for the same evidence/verify contract as Volume."""
    def __init__(self,count,rows):
        self.count = count
        self.by_number = rows

    def __len__(self):
        return self.count

    def __getitem__(self,index):
        ensure(index+1 in self.by_number,"unbound_page")
        return self.by_number[index+1]


class _SelectionVolume:
    evidence = Volume.evidence
    verify = Volume.verify

    def __init__(self,source,count,rows):
        self.source = source
        self.pages = _Pages(count,rows)


def _read_pages(item,access,numbers,check):
    """Only fetch the selected and linked pages of the currently readable edition."""
    from ..academic_reading import Page, digest
    from ..discovery_sources import source_queryset, edition_revision
    check()
    edition = source_queryset("edition",access).select_related(
        "active_catalog_revision__reader_asset","active_catalog_revision__document_revision"
    ).get(pk=item["edition"])
    publication = edition.active_catalog_revision
    revision,asset = publication.document_revision,publication.reader_asset
    stamp = edition_revision(publication.pk,revision.pk,revision.text_checksum,asset.access_status)
    ensure(stamp==item["revision"] and item["scope"]==f"edition:{edition.pk}:{stamp}"
           and str(edition.work_id)==item["work"] and str(asset.pk)==item["asset"]
           and str(revision.pk)==item["rev"] and revision.is_active and revision.asset_id==asset.pk
           and asset.access_status==item["access"] and item["access"] in access,"withdrawn_or_revised")
    ensure(numbers and 1<=min(numbers)<=max(numbers)<=asset.page_count,"bad_page")
    pages = {}
    rows = revision.page_snapshots.filter(page_number__in=numbers).values_list(
        "page_number","pk","printed_label","text","content_hash")
    for n,pk,label,text,checksum in rows.iterator(chunk_size=64):
        if len(pages)%64==0:
            check()
        ensure(n not in pages and digest(text)==checksum,"page_integrity")
        pages[n] = Page(n,str(pk),label,text,checksum)
    ensure(pages.keys()==numbers,"missing_page")
    check()
    return _SelectionVolume(item,asset.page_count,pages)


def _needed_pages(engine,item,selections):
    """No counts or identifiers of other editions or held notes enter the response."""
    ensure(isinstance(selections,(list,tuple)) and 1<=len(selections)<=64,"batch_limit")
    numbers,near = set(),set()
    for ref in selections:
        ensure(isinstance(ref,dict) and all(ref.get(k)==item[k] for k in
               ("work","asset","edition","rev","revision")) and isinstance(ref.get("segments"),list)
               and 1<=len(ref["segments"])<=100,"wrong_source")
        for s in ref["segments"]:
            ensure(isinstance(s,dict) and type(s.get("page_number")) is int
                   and isinstance(s.get("page_id"),str),"bad_page")
            numbers.add(s["page_number"])
            near.update(engine.by_page.get((item["edition"],s["page_id"]),()))
    units = {u for pid in near for u in engine.by_excerpt[pid]}
    excerpts = {p for u in units for p,_ in engine.groups[u][1].evidence}
    for pid in excerpts:
        proof = engine.view.positions[pid]["proof"]
        ensure(proof["edition"]==item["edition"] and proof["rev"]==item["rev"],"outside_scope")
        numbers.update(s["page_number"] for s in proof["segments"])
    return numbers


def selection_links(user,generation,partition,knowledge,item,selections,check):
    """Internal service entry. Restrict access before fetching any text of the requested edition."""
    view = partition.restrict(user,generation,[item["edition"]])
    engine = SelectionReadings(user,generation,view,knowledge,check)
    ensure(item["revision"]==view.scope[item["edition"]],"different_edition")
    book = _read_pages(item,engine.authority[0],_needed_pages(engine,item,selections),check)
    return engine.lookup_many(book,selections)

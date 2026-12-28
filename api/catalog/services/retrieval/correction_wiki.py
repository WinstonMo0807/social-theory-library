"""Event-driven draft for staff checking original quotations. No edits to the catalogue.

The prior intervals are witnessed by retained EvidenceSpan + historical Page, never a
synthetic RevisionPage. Don't send the texts, private links or names to the native Wiki.
"""
from dataclasses import asdict
from uuid import UUID

from ..academic_links import ResearchLinks
from ..academic_reading import digest, ensure
from . import citation_changes as cc


def comparison(report, before, after, edits, event, edition):
    """Keep the old sources distinct. Page-level changes require rechecking the wider context."""
    blocks, verified = [], set()
    for stage, rows, stamp in (("before",before,report["old_witness"]),("after",after,report["current_witness"])):
        for row in rows:
            entry = dict(kind="source_range", state="machine_draft", stage=stage,
                         refs=[row["key"],stamp], changes=row["changes"], literal=row["literal"])
            verified.update(entry["refs"])
            blocks.append(dict(entry,id=digest(entry)))
    graph = ResearchLinks(blocks, verified)
    ensure(len(blocks) == len(graph.nodes) and len(before) and len(after), "no_bound_intervals")
    direct = graph.affected([r["key"] for r in before if r["changes"]])
    scope = graph.affected([report["old_witness"]])
    ensure(direct <= scope and len(scope) == len(before) and
           not scope.intersection(graph.affected([report["current_witness"]])), "mixed_witnesses")
    key = digest(["stl-citation-check-1",edition,event])
    return dict(key=key, prior=sorted(scope), direct=sorted(direct),
                active=sorted(graph.affected([report["current_witness"]])),
                edits=[asdict(e) for e in edits], page=report["page"],
                previously=report["old_length"], now=report["current_length"])


def anchors(book, n, edits, locs):
    """Use verified current search anchors for navigation only. No inferred old/new alignment."""
    output = []
    src = book.source
    for key, loc in locs.items():
        ensure(str(UUID(key)) == key == loc["anchor_id"] and
               (loc["edition_id"],loc["asset_id"],loc["document_revision_id"],loc["work_id"])
               == (src["edition"],src["asset"],src["rev"],src["work"]), "changed_edition")
        part, = loc["segments"]
        a,b = part["start"],part["end"]
        ensure(part["page_number"] == n and part["validation"] == "verified_text" and
               0 <= a < b <= len(book.pages[n-1].text) and
               book.pages[n-1].text[a:b] == part["exact"] == loc["exact"]
               and part["content_hash"] == digest(loc["exact"]) and
               loc["content_hash"] == digest([loc["exact"]]), "changed_text")
        affected = [i for i,e in enumerate(edits) if e.touches(a,b,old=False)]
        output.append(dict(a=a,b=b,anchor=key,stamp=loc["content_hash"],affected=affected,
                           link=f"https://books.winstonmo.com/reader/{UUID(src['asset'])}?page={n}"
                                f"&anchor={key}&revision={UUID(src['rev'])}"))
    ensure(output, "no_current_source")
    return sorted(output,key=lambda d:(d["a"],d["b"],d["anchor"]))


def render(case, locations):
    """Retrospective two-step task. History explicitly identifies the date-independent replay."""
    key = case["key"]
    n = case["page"]
    prefix = ("机器整理的原文核读草稿，未经学术审核。仅供隔离环境核对已采用勘误。"
              "下列版本为历史记录回放，不能代替当时的书页或编辑意见。")
    first = (f"旧出处复核 · PDF 第 {n} 页\n\n"
             f"该页留存 {len(case['prior'])} 个旧原文区间，其中 {len(case['direct'])} 个与改动相交。"
             "复核时保留原修订和区间。旧出处暂不用于现行引文。")
    content = prefix+"\n\n"+first
    empty = dict(content=content, status="draft", publication_eligible=False,
                 retrieval_eligible=False, dependencies=case["prior"], links=[])
    changes = case["edits"]
    ensure(changes and not any(e["coarse"] for e in changes) and 1 <= len(locations) <= 32, "manual_review")
    lines = [prefix,"",first,"",f"现行校订核对 · PDF 第 {n} 页","",
             f"本页由 {case['previously']} 个字符变为 {case['now']} 个字符。"
             f"逐字对齐有 {len(changes)} 处差异，其中 {sum(e['whitespace'] for e in changes)} 处只涉及空白。"
             "请核对其余差异是否影响原话、发言者或适用条件。旧引文未自动移位。","",
             "下列区间按当前修订的字符序号列出，起点从零计，终点不含。只列有变化的区间和邻近原文。",""]
    for change in changes:
        if not change["whitespace"]:
            a,b = change["before"]
            x,y = change["after"]
            lines.append(f"- 旧字符 {a}–{b} → 现字符 {x}–{y}")
    lines.extend(["","### 现行原文",""])
    urls = []
    used = set()
    for loc in locations:
        if not loc["affected"]:
            continue
        indices = set(loc["affected"])-used
        if not indices:
            continue
        used.update(indices)
        urls.append(loc["link"])
        lines.append(f"- [原页 {n} · 字符 {loc['a']}–{loc['b']}]({loc['link']}) · "
                     f"另含 {len(indices)} 处待核差异")
    missing = len(changes)-len(used)
    if missing:
        lines.extend(["",f"另有 {missing} 处差异落在窗口边界或间隙，须回原页核对。"])
    ensure(urls, "no_linked_differences")
    newer = dict(empty,content="\n".join(lines),dependencies=case["active"]+[digest(r) for r in locations],
                 links=[digest(url) for url in urls])
    # Use the upstream machine-projection contract. Only an unshared draft is eligible.
    spec = dict(slug="stl-d2-auto-"+key[:24], title=f"引文校订核读 · PDF 第 {n} 页（机器待核）",
                page_type="comparison",status="draft",
                page_metadata=dict(origin="stl_machine_draft",protocol="d2-passage-1",projection=key))
    return dict(spec=spec, versions=[empty,newer], case=digest(case), linked=len(used), gaps=missing)


def task(row, book, user, check):
    """Generate one public-source machine draft for this retained correction and no other source."""
    from catalog.models import EvidenceSegment
    from .locators import current_source_locators
    ensure(book.source["access"] == row.asset.access_status == row.applied_asset.access_status == "public",
           "unavailable_source")
    data = cc.inspect(row,book,user,check)
    events = data["report"]["event"]
    ensure(events["same_document"] and events["current"] and all(
        e["status"] == "completed" and e["consumers"] and
        all(s in ("completed","skipped") for s in e["consumers"].values()) for e in events["current"]),
        "projection_pending")
    case = comparison(data["report"],data["before"],data["after"],data["edits"],
                      str(row.publication_event_id),book.source["edition"])
    keys = [str(k) for k in EvidenceSegment.objects.filter(page__document_revision_id=book.source["rev"],
        page__page_number=case["page"],anchor__validation="verified_text")
        .order_by("anchor_id").values_list("anchor_id",flat=True).distinct()[:65]]
    ensure(0 < len(keys) <= 64, "anchor_budget")
    check()
    locs = current_source_locators([dict(anchor_id=k) for k in keys],["public"])
    ensure(set(keys)==locs.keys(), "source_withdrawn")
    selected = anchors(book,case["page"],data["edits"],locs)
    check()
    return render(case,selected)

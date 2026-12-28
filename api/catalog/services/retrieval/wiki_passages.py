"""Evidence-addressed working pages. The native page is never an independent source."""
from collections import defaultdict
import re
from uuid import UUID

from ..academic_reading import digest, ensure
from . import argument_reading as ar


LABELS = {"definition":"界定用语", "condition":"限定或例外用语",
          "revision":"修正用语", "objection":"异议或反例用语", "note":"注释用语"}


def public_blocks(index, sources, check):
    """Join the verified guide to actual current public STL anchors, never by search chunk ID."""
    book = index.book
    ensure(book.source["access"] == "public", "not_public")
    by_page = defaultdict(list)
    for src, text in sources.values():
        ensure(src.access == "public" and src.scope == book.source["scope"]
               and src.file_sha256 == book.source["asset_hash"]
               and src.revision_checksum == book.source["text_hash"] and
               (src.work,src.edition,src.asset,src.revision) ==
               tuple(book.source[k] for k in ("work","edition","asset","rev")), "source_drift")
        ref = book.evidence([(s["page_number"],s["start"],s["end"]) for s in src.segments])
        ensure("\n".join(book.verify(ref)) == text and digest(text) == src.text_hash, "anchor_drift")
        for s in src.segments:
            by_page[s["page_number"]].append((s["start"],s["end"],src))
    graph = ar.passage_links(index,check)
    blocks = {}
    for node in graph.collection(kind="passage_cue"):
        if node["role"] not in LABELS:
            continue
        n,a,b = node["span"]
        covered = [src for x,y,src in by_page[n] if x <= a < b <= y]
        if not covered:
            continue
        src = min(covered,key=lambda s:(s.length,s.anchor))
        mention = graph.nodes[node["parents"][0]]
        _,x,y = mention["span"]
        form = " ".join(book.pages[n-1].text[x:y].split())
        if not re.fullmatch(r"[\w ]{1,80}",form):
            continue
        evidence = dict(work=src.work,edition=src.edition,asset=src.asset,revision=src.revision,
                        anchor=src.anchor,checksum=src.anchor_hash,page=n,start=a,end=b,
                        sentence=node["refs"][0],cue=node["refs"][1],term=mention["refs"][0],
                        mention=mention["id"],block=node["id"],target_kind=node["target_kind"],
                        target=node["target"],role=node["role"])
        blocks[node["id"]] = dict(evidence=evidence,form=form)
    return blocks


def draft(blocks, selected, *, withdrawn=()):
    """Regenerate only live blocks of the selected reading list. No invented replacement."""
    ensure(selected and len(set(selected)) == len(selected), "empty_or_duplicate")
    inactive = set(withdrawn)
    rows = []
    dependencies = []
    identity = None
    for key in selected:
        if key not in blocks:
            continue
        block = blocks[key]
        e = block["evidence"]
        ensure(key == e["block"] and e["role"] in LABELS and
               re.fullmatch(r"[\w ]{1,80}",block["form"]), "invalid_block")
        if any(e[field] in inactive for field in ("work","edition","asset","revision","anchor","sentence",
                                                   "cue","term","mention","block","target")):
            continue
        group = (e["edition"],e["revision"],e["target_kind"],e["target"])
        ensure(identity in (None,group), "different_subject")
        identity = group
        asset, anchor, revision = (UUID(e[k]) for k in ("asset","anchor","revision"))
        n,a,b = e["page"],e["start"],e["end"]
        ensure(all(type(v) is int for v in (n,a,b)) and n > 0 and 0 <= a < b, "invalid_coordinates")
        url = f"https://books.winstonmo.com/reader/{asset}?page={n}&anchor={anchor}&revision={revision}"
        rows.append(f'- {LABELS[e["role"]]} · 「{block["form"]}」 · [PDF 第 {n} 页]({url})'
                    f' · 字符 [{a}, {b})')
        dependencies.append(e)
    content = "\n".join(["机器整理的原文核读草稿，未经学术审核。", "",
        "各处说的是同一个意思吗？请核对说话者、所指、条件和例外。"
        "词形和提示语只供查页，不能据此断定作者的立场或理论变化。", "",
        *(rows or ["本次没有可供引用的原文，请重新核验出处。"])])
    return dict(content=content, dependencies=dependencies, revision=digest([content,dependencies]),
                status="draft", publication_eligible=False, retrieval_eligible=False)

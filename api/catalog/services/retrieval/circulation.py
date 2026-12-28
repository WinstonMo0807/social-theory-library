"""Compute a reversible, narrower working set. No edits to catalog or index rows."""
from dataclasses import dataclass
from uuid import UUID, uuid5

from ..academic_reading import ensure, digest
from .wiki_passages import draft


@dataclass(frozen=True)
class Projection:
    documents: tuple
    suppressed: frozenset
    evidence_hash: str

    def payload(self, shelf, epoch):
        ensure(type(epoch) is int and epoch > 0 and len(shelf) == 64, "bad_projection")
        return dict(Shelf=shelf, Epoch=epoch, Expires=epoch+90_000_000_000, Active=list(self.documents))

    def comparison(self, blocks, selected):
        """A link between two readings does not assert identical senses or historical influence."""
        ensure(len(selected) == 2 and len(set(selected)) == 2 and digest(blocks) == self.evidence_hash,
               "pair_required")
        left, right = (blocks[k]["evidence"] for k in selected)
        ensure(left["edition"] != right["edition"] and left["work"] != right["work"]
               and left["target_kind"] == right["target_kind"] and left["target"] == right["target"],
               "unrelated_mentions")
        content = ["机器整理的跨书核读草稿，未经学术审核。", "",
                   "请分别核对原句的说话者、讨论对象、适用条件和可能的异议。"
                   "共用词条只便于查找，不足以证明同义、赞同或思想承继。"]
        deps = []
        for k in selected:
            if k in self.suppressed:
                continue
            single = draft(blocks, [k])
            deps.extend(single["dependencies"])
            link = single["content"].splitlines()[-1]
            ensure(link.startswith("- ") and blocks[k]["evidence"]["anchor"] in link, "link_changed")
            content.extend(["",link])
        if not deps:
            content.extend(["","本次没有可供引用的原文，请重新核验出处。"])
        text = "\n".join(content)
        return dict(content=text, status="draft", dependencies=deps, revision=digest([text,deps]),
                    publication_eligible=False, retrieval_eligible=False)


def project(books, current, catalog_hashes, generation, blocks, withdrawn=()):
    """Compare the sealed inventory with a fresh *authorized* edition list.

    Recompute from source on every restoration. A missing publication, file, or
    document disables all its descendants. A local cue can be held separately.
    """
    off = set(withdrawn)
    items = {row["edition"]:row for row in current}
    ensure(len(items) == len(current), "ambiguous_current_edition")
    docs = set()
    visible = set()
    for ed, book in books.items():
        info = book["info"]
        old = info["source"]
        ensure(old["edition"] == ed and old["access"] == book["access"], "wrong_edition")
        doc = str(uuid5(UUID(book["kb"]),info["document"]))
        if (book["complete"] is not True or info["generation"] != generation or old != items.get(ed)
                or book["access"] not in ("registered","public")
                or not book["file_hash"] or book["file_hash"] != catalog_hashes.get(old["asset"])
                or off.intersection([doc,info["document"],book["file_hash"],info["publication"],
                                     info["structure"],info["text_hash"],*old.values()])):
            continue
        ensure(doc not in docs, "duplicate_document")
        docs.add(doc)
        if old["access"] == "public":
            visible.add(ed)
    suppressed = set()
    for k, row in blocks.items():
        e = row["evidence"]
        ed = e["edition"]
        ensure(e["block"] == k and ed in books, "missing_source")
        source = books[ed]["info"]["source"]
        ensure(all(source[x] == e[x] for x in ("work","asset","edition"))
               and source["rev"] == e["revision"], "foreign_reference")
        if ed not in visible or off.intersection(e[x] for x in (
                "cue","mention","block","anchor","sentence","term","target","checksum")):
            suppressed.add(k)
    return Projection(tuple(sorted(docs)),frozenset(suppressed),digest(blocks))

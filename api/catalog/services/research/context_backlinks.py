"""Follow citations to the exact characters restored to a neighbour, in this authorized view."""
from ..academic_reading import ensure
from ..retrieval import ordered_compilation as oc, argument_roles, chapter_lookups

VERSION = "context-backlinks-1"


def cited_elsewhere(book, view, record, additions):
    """A use in the next passage says nothing about its role in the current one."""
    uses = []
    for side, missing in additions.items():
        ensure(side in {"前文","后文"}, "invalid_side")
        parent = record["context"][0 if side=="前文" else -1]
        ensure(parent["id"] not in {r["id"] for r in record["coverage"]}, "not_neighbour")
        left, right = argument_roles.interval(book, parent, missing)
        ensure(left==0 if side=="前文" else right==sum(map(len, book.verify(parent))), "not_edge")
        for unit in view.graph.backlinks(parent["id"]):
            if unit.get("protocol") != oc.VERSION or unit["input"] == record["source"]["input"]:
                continue
            ensure(unit["id"] in view.notes and unit["edition"]==book.source["edition"]
                   and unit["state"]=="machine_candidate" and unit["approval"]=="unreviewed"
                   and not unit.get("owner"), "wrong_view")
            hits = []
            for choice in unit["evidence"]:
                if choice["role"]=="context":
                    continue
                ref = choice["ref"]
                if not any(a["page_id"]==b["page_id"] and a["start"]<b["end"] and b["start"]<a["end"]
                           for a in missing["segments"] for b in ref["segments"]):
                    continue
                start, end = argument_roles.interval(book, parent, ref)
                overlap = chapter_lookups.narrow(book, parent, max(start,left), min(end,right))
                hits.append(dict(role=choice["role"], ref=ref, overlap=overlap))
            if hits:
                uses.append(dict(side=side, unit=unit["id"], hits=hits))
    return sorted(uses, key=lambda u:(u["side"]=="后文", u["unit"]))

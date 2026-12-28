"""Keep an already reviewed subset synchronized with the current, authorized reading graph.

No expansion of the native worksheet when additional local readings appear.
A suspended source disables both direct uses and unquoted model context.
"""
from collections import defaultdict

from ..academic_reading import digest, ensure
from . import worksheet_review as review


def witnesses(records, units):
    """Input sentence -> (selected as evidence, present only in the input)."""
    direct, exposed, seen = defaultdict(set), defaultdict(set), set()
    for record in records:
        context = {ref["id"] for ref in record["context"]}
        for entry in record["entries"]:
            uid = entry["unit"]["id"]
            if uid not in units:
                continue
            selected = {p["parent"]["id"] for p in entry["selected"]}
            ensure(uid not in seen and selected and selected <= context, "wrong_input")
            seen.add(uid)
            for mid in context:
                exposed[mid].add(uid)
            for mid in selected:
                direct[mid].add(uid)
    ensure(seen == set(units), "incomplete_exposure")
    return {mid: (direct[mid], uids-direct[mid]) for mid, uids in exposed.items()}


class BoundWorksheet:
    """Bind the previously delivered, annotated version to immutable source blocks."""

    def __init__(self, sheet, previous, annotated, findings, visible):
        _, checked = review.revisions(sheet, previous, findings, visible)
        ensure(annotated == checked, "different_review")
        self.sheet = sheet
        self.group = sheet.spec["page_metadata"]["projection"]
        self.proofs = dict(checked["draft"]["dependencies"])
        self.original = digest(previous)
        self.warnings = {}
        for uid, proof in previous["draft"]["dependencies"]:
            if proof != self.proofs[uid]:
                reasons = sorted(review.CAUTION.intersection(findings[uid]["reasons"]))
                self.warnings[uid] = ("\n\n> " + review.NOTICE +
                                      "、".join(review.SIGNS[k] for k in reasons) + "。仅供复核。")
        ensure(self._render(set()) == checked, "changed_annotation")
        self.pin = digest(checked)

    def _render(self, held):
        page = self.sheet.render(held)
        draft = page["draft"]
        body = draft["content"]
        deps = [[uid, self.proofs[uid]] for uid, _ in draft["dependencies"]]
        for uid, warning in self.warnings.items():
            if uid not in held:
                block = self.sheet.blocks[uid]
                ensure(body.count(block) == 1, "missing_warning_target")
                body = body.replace(block, block + warning)
        draft.update(content=body, dependencies=deps, revision=digest([body,deps]))
        return page

    def current(self, task):
        """Deny stale authority, changed dependencies and release before revalidation."""
        state = task.sync()
        ensure(self.group in task.pages, "wrong_edition")
        live = task.desired(self.group)
        actual = task.pages[self.group]
        units = self.sheet.blocks.keys()
        ensure(self.sheet.spec == live["spec"] and self.sheet.heading == actual.heading
               and digest(self.sheet.render()) == self.original and digest(self._render(set())) == self.pin
               and units <= actual.blocks.keys(), "changed_worksheet")
        for uid in units:
            ensure(self.sheet.blocks[uid] == actual.blocks[uid]
                   and self.sheet.sections[uid] == actual.sections[uid]
                   and self.sheet.graph.nodes[uid] == actual.graph.nodes[uid], "changed_basis")
        held = units & task.held
        result = self._render(held)
        exposed = dict(result["draft"]["dependencies"]).keys()
        ensure(exposed == units - held == units & dict(live["draft"]["dependencies"]).keys()
               and all((text in result["draft"]["content"]) == (uid in exposed)
                       for uid, text in self.sheet.blocks.items())
               and state == task.sync(), "stale_draft")
        return result

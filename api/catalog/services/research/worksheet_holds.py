"""Project the complete set of unresolved source disputes onto an existing private worksheet.

Only a subset of the caller's currently authorized and validated draft may be shown.
The caller retains its authority, the dispute log and any human decisions.
"""
from ..academic_reading import digest, ensure
from .worksheet_sources import BoundWorksheet, witnesses


class WorksheetHolds(BoundWorksheet):
    def __init__(self, sheet, previous, annotated, findings, visible, records):
        super().__init__(sheet, previous, annotated, findings, visible)
        self.uses = witnesses(records, set(sheet.blocks))
        for mid, (direct, context) in self.uses.items():
            ensure(not direct & context and direct | context == sheet.graph.affected([mid]),
                   "changed_source_dependencies")
        self.identity = self._identity()

    def _identity(self):
        return digest([self.sheet.graph.nodes, self.sheet.sections, self.pin,
                       {mid: [sorted(d), sorted(c)] for mid, (d, c) in self.uses.items()}])

    def project(self, disputes, current):
        """Each open case maps to a sentence. Releasing a case never releases another case."""
        current()
        ensure(type(disputes) is dict and all(isinstance(uid, str) and uid and
               isinstance(mid, str) and mid in self.uses for uid, mid in disputes.items()),
               "unknown_source_hold")
        snapshot = dict(disputes)
        ensure(self._identity() == self.identity and digest(self.sheet.render()) == self.original
               and digest(self._render(set())) == self.pin, "stale_sheet")
        direct, background = set(), set()
        for mid in set(snapshot.values()):
            cited, exposed = self.uses[mid]
            direct.update(cited)
            background.update(exposed)
        hidden = direct | background
        ensure(hidden == self.sheet.graph.affected(set(snapshot.values())), "changed_source_scope")
        output = self._render(hidden)
        draft = output["draft"]
        visible = self.sheet.blocks.keys() - hidden
        ensure(output["spec"]["status"] == draft["status"] == "draft"
               and draft["publication_eligible"] is draft["retrieval_eligible"] is False
               and draft["dependencies"] == [[k, self.proofs[k]] for k in self.sheet.blocks if k in visible]
               and all((text in draft["content"]) == (uid in visible) for uid, text in self.sheet.blocks.items())
               and all((notice in draft["content"]) == bool(
                   {k for k in visible if self.warnings.get(k) == notice}) for notice in self.warnings.values()),
               "wrong_worksheet_subset")
        current()
        ensure(snapshot == disputes and self.identity == self._identity(), "changed_holds")
        return output, dict(open_cases=len(snapshot), sources=len(set(snapshot.values())),
                            cited=len(direct), context_only=len(background-direct), held=len(hidden),
                            visible=len(visible), events=digest(snapshot))

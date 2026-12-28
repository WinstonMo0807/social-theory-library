"""Reconcile disputes on a single authorized, annotated machine worksheet in memory.

Input is the whole set of unresolved cases, never a sequence of toggle operations.
One affected text may have independent open cases and a reading may depend on several texts.
"""
from ..academic_reading import digest, ensure
from . import worksheet_evidence as notes
from .worksheet_sources import witnesses


class AnnotatedHolds:
    def __init__(self, book, records, sheet, findings, visible, check, current, *, expected):
        current()
        self.current = current
        self.inputs = book,records,sheet,findings,visible,check
        self.original = notes.project(*self.inputs)
        ensure(digest(self.original.page)==expected,"different_annotation")
        self.uses = witnesses(records,self.original.scope.keys())
        self.identity = self.fingerprint()
        current()

    def fingerprint(self):
        book,records,sheet,findings,visible,_ = self.inputs
        ensure(book.source.get("access")=="public","unavailable_source")
        return digest([book.snapshot,book.source,sheet.render(),sheet.graph.nodes,sheet.sections,
                       [r["id"] for r in records],sorted(sheet.blocks.keys() & set(visible)),
                       {u:findings[u] for u in sheet.blocks},
                       {mid:[sorted(a),sorted(b)] for mid,(a,b) in self.uses.items()},
                       self.original.page,self.original.graph.nodes,self.original.scope])

    def project(self, disputes):
        self.current()
        ensure(type(disputes) is dict and all(type(k) is str and k and type(mid) is str and mid in self.uses
               for k,mid in disputes.items()),"unknown_source_hold")
        before = dict(disputes)
        ensure(self.fingerprint()==self.identity,"changed_basis")
        off = set(before.values())
        selected,context = set(),set()
        for mid in off:
            cited,exposed = self.uses[mid]
            selected.update(cited)
            context.update(exposed)
        hidden = selected|context
        basis = self.original
        expected = basis.scope.keys()-hidden
        ensure(basis.graph.affected(off) & basis.scope.keys()==hidden,"different_input_effect")

        # Rebuild all annotations of this page, including sibling backlinks and qualifications.
        # A restored draft is never copied out of the previous version.
        result = notes.project(*self.inputs,withdrawn=off)
        page = result.page
        draft = page["draft"]
        ensure(result.scope.keys()==expected==dict(draft["dependencies"]).keys()
               and expected=={n["id"] for n in result.graph.collection(kind="wiki_block")}
               and page["spec"]==basis.page["spec"] and draft["status"]=="draft"
               and draft["retrieval_eligible"] is draft["publication_eligible"] is False
               and draft["revision"]==digest([draft["content"],draft["dependencies"]])
               and (bool(off) or page==basis.page),"wrong_annotated_subset")
        for key in hidden|off:
            ensure(key not in result.graph.nodes and not result.graph.backlinks(key),"stale_backlink")
        # Removing one sibling can shrink or eliminate a shared citation but never change a role.
        groups = {}
        for group in basis.graph.collection(kind="shared_excerpt"):
            roles = [r for r in group["roles"] if r[0] in expected]
            if len(roles)>1:
                groups[group["refs"][0]]=roles
        actual = result.graph.collection(kind="shared_excerpt")
        ensure(len(actual)==len(groups) and {g["refs"][0]:g["roles"] for g in actual}==groups
               and all(g["parents"]==[uid for uid,_ in g["roles"]] for g in actual),"changed_shared_roles")
        self.current()
        ensure(disputes==before and self.fingerprint()==self.identity,"moved")
        return result,dict(open_cases=len(before),sources=len(off),cited=len(selected),
                           context_only=len(context-selected),held=len(hidden),visible=len(expected),
                           groups=len(groups),events=digest(before))

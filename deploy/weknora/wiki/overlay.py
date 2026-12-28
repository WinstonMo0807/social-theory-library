"""Compose the reviewed keyword overlay and a narrowly scoped Wiki provenance patch."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
ORIGINAL = "3c9f4fbdc536d8e42037006320ac92ef4eabd8d8cde4f6f80cd38be809f16a0e"


def prepare(repo, dest):
    repo, dest = repo.resolve(), dest.resolve()
    base = dest/"keyword"
    base.mkdir(mode=0o700)
    runpy.run_path(str(HERE.parent/"keyword"/"overlay.py"))["prepare"](repo,base)
    overlay = json.loads((base/"overlay.json").read_bytes())
    src = repo/"internal/handler/wiki_page.go"
    if sha256(src.read_bytes()).hexdigest() != ORIGINAL:
        raise ValueError("unreviewed Wiki handler")
    code = src.read_text()
    edits = [
        ('ctx := types.WithWikiEditSource(c.Request.Context(), types.WikiEditSourceUser)\n\tcreated, err :=',
         '''ctx, ok := stlDraftContext(c.Request.Context(), c.GetHeader(stlDraftHeader), nil, &page, 0)
\tif !ok {
\t\tc.JSON(http.StatusBadRequest, gin.H{"error": "Invalid machine draft"})
\t\treturn
\t}

\tcreated, err :='''),
        ('updated, err := h.wikiService.UpdatePage(ctx, &page)',
         '''ctx, ok := stlDraftContext(ctx, c.GetHeader(stlDraftHeader), existing, &page, req.Version)
\tif !ok {
\t\tc.JSON(http.StatusConflict, gin.H{"error": "Draft has changed"})
\t\treturn
\t}
\tupdated, err := h.wikiService.UpdatePage(ctx, &page)'''),
        ('ctx, created, "manual_create"', 'ctx, created, stlWikiActivity(ctx, "create")'),
        ('ctx, updated, "manual_edit"', 'ctx, updated, stlWikiActivity(ctx, "edit")'),
    ]
    for old,new in edits:
        if code.count(old) != 1:
            raise ValueError("unexpected Wiki handler")
        code = code.replace(old,new)
    patched = dest/src.name
    with patched.open("x") as out:
        out.write(code)
    overlay["Replace"][str(src)] = str(patched)
    for name in ("stl_draft.go","stl_draft_test.go"):
        target = src.parent/name
        if target.exists():
            raise FileExistsError(target)
        overlay["Replace"][str(target)] = str(HERE/name)
    with (dest/"overlay.json").open("x") as out:
        json.dump(overlay,out)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]),Path(sys.argv[2]))

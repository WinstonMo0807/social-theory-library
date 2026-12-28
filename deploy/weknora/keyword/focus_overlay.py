"""Build the opt-in v0.9.1 overlay without changing the frozen first experiment."""
import json
from pathlib import Path
import sys

from overlay import prepare


def focus(repo, dest, *, test=False):
    repo, dest = repo.resolve(), dest.resolve()
    prepare(repo, dest)
    source = dest/"repository.go"
    before, method = source.read_text().split("func (q *qdrantRepository) KeywordsRetrieve(",1)
    method, after = method.split("// Every collection that matched the base name failed",1)
    start = "scrollResult, err := q.client.Scroll(ctx, &qdrant.ScrollPoints{"
    stop = "WithPayload:    qdrant.NewWithPayload(true),\n\t\t})"
    if method.count(start)!=1 or method.count(stop)!=1:
        raise ValueError("upstream scroll changed")
    method = method.replace(start,"scrollResult, err := collectFocused(ctx, q.client.Scroll, &qdrant.ScrollPoints{")
    method = method.replace(stop,stop[:-1]+', params.Query, stlEnabled && stlFocus == "on")')
    new = dest/"focused.go"
    with new.open("x") as f:
        f.write(before+"func (q *qdrantRepository) KeywordsRetrieve("+method+
                "// Every collection that matched the base name failed"+after)
    pkg = repo/"internal/application/repository/retriever/qdrant"
    overlay = json.loads((dest/"overlay.json").read_bytes())
    files = overlay["Replace"]
    files[str(pkg/"repository.go")] = str(new)
    for name in ["focus.go"] + (["focus_test.go","focus_probe_test.go"] if test else []):
        if (pkg/name).exists():
            raise FileExistsError(name)
        files[str(pkg/name)] = str(Path(__file__).resolve().with_name(name))
    with (dest/"focus.json").open("x") as f:
        json.dump(overlay,f)


if __name__ == "__main__":
    focus(Path(sys.argv[1]),Path(sys.argv[2]),test="--test" in sys.argv[3:])

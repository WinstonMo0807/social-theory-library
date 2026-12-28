"""Create a Go build overlay. Never rewrite upstream or an installed executable."""
from hashlib import sha256
import json
from pathlib import Path
import sys

ORIGINAL = "feef6ca98967ec2860214fcd0790fdf4dc89cda6458b545d47b894a7fd37990a"


def prepare(repo, dest, *, replay=False, shelf=False):
    package = repo.resolve() / "internal/application/repository/retriever/qdrant"
    src = package / "repository.go"
    if sha256(src.read_bytes()).hexdigest() != ORIGINAL:
        raise ValueError("unreviewed Qdrant adapter")
    before, after = src.read_text().split("func (q *qdrantRepository) KeywordsRetrieve(", 1)
    after = "func (q *qdrantRepository) KeywordsRetrieve(" + after
    edits = [
        ("limit := uint32(params.TopK)", "limit, stlEnabled := stlWindow(params)"),
        ("// Limit results to topK", "if stlEnabled {\n\t\tstlRank(params, queryTokens, allResults)\n\t}\n\n\t// Limit results to topK"),
    ]
    for old, new in edits:
        if after.count(old) != 1:
            raise ValueError("upstream keyword path changed")
        after = after.replace(old, new)
    dest = dest.resolve()
    output = dest / "repository.go"
    with output.open("x") as f:
        f.write(before + after)
    files = {str(src): str(output)}
    for name in ("stl_keyword.go", "stl_keyword_test.go"):
        if (package / name).exists():
            raise FileExistsError(name)
        files[str(package / name)] = str(Path(__file__).resolve().with_name(name))
    if replay or shelf:
        # Use the upstream rank fusion verbatim, without linking unrelated services.
        fusion = repo.resolve() / "internal/application/service/knowledgebase_search_fusion.go"
        if sha256(fusion.read_bytes()).hexdigest() != "db885f11b07f8c6890cd787130f9aee8de9b9c5f2ca78dc483b572604e18b664":
            raise ValueError("unreviewed fusion")
        with (dest / "fusion_test.go").open("x") as f:
            f.write(fusion.read_text().replace("package service", "package qdrant", 1))
        files[str(package / "stl_fusion_test.go")] = str(dest / "fusion_test.go")
        if replay:
            files[str(package / "stl_replay_test.go")] = str(Path(__file__).resolve().with_name("replay_test.go"))
        if shelf:
            target = package / "stl_shelf_test.go"
            if target.exists():
                raise FileExistsError(target)
            files[str(target)] = str(Path(__file__).resolve().with_name("shelf_test.go"))
    with (dest / "overlay.json").open("x") as f:
        json.dump({"Replace": files}, f)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), replay="--replay" in sys.argv[3:],
            shelf="--shelf" in sys.argv[3:])

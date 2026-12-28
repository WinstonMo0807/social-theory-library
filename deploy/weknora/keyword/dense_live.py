"""Temporary service instrumentation. Log only dimensions, counts and HNSW width."""
from pathlib import Path
import json
import sys

from dense_overlay import prepare,HERE


def live(repo,dest):
    prepare(repo,dest)
    config=json.loads((dest/"dense.json").read_bytes())
    mapping=config["Replace"]
    pkg=repo/"internal/application/repository/retriever/qdrant"
    key=str(pkg/"dense.go")
    # The shared base overlay always contributes its keyword unit test.
    if mapping.pop(str(pkg/"stl_keyword_test.go"))!=str(HERE/"stl_keyword_test.go"):
        raise ValueError("unexpected test mapping")
    if mapping[key]!=str(HERE/"dense.go") or any(k.endswith("_test.go") for k in mapping):
        raise ValueError("unexpected service overlay")
    source=(HERE/"dense.go").read_text()
    needle="return &q.SearchParams{HnswEf:"
    if source.count(needle)!=1 or source.count("import (")!=1:
        raise ValueError("changed implementation")
    source=source.replace("import (",'import (\n\t"fmt"\n\t"os"').replace(needle,"result := &q.SearchParams{HnswEf:")
    at=source.rindex("}")
    instrument=source[:at]+'''\tfmt.Fprintf(os.Stderr, "STL_DENSE_V1 %d %d %d %d %d\\n", len(p.KnowledgeBaseIDs), len(p.KnowledgeIDs), len(p.Embedding), p.TopK, result.GetHnswEf())
    return result
}
'''
    path=dest/"observed.go"
    with path.open("x") as out:
        out.write(instrument)
    mapping[key]=str(path)
    with (dest/"live.json").open("x") as out:
        json.dump(config,out)


if __name__=="__main__":
    live(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())

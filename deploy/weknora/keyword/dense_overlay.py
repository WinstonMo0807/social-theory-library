"""Compose bounded vector and text overlays. Only the test driver supports an exact control."""
from pathlib import Path
from hashlib import sha256
import json
import sys

from focus_overlay import focus


HERE=Path(__file__).resolve().parent


def prepare(repo,dest,*,test=False):
    repo,dest=repo.resolve(),dest.resolve()
    focus(repo,dest,test=test)
    overlay=json.loads((dest/"focus.json").read_bytes())
    files=overlay["Replace"]
    pkg=repo/"internal/application/repository/retriever/qdrant"
    source=Path(files[str(pkg/"repository.go")]).read_text()
    start,method=source.split("func (q *qdrantRepository) VectorRetrieve(",1)
    method,end=method.split("func (q *qdrantRepository) KeywordsRetrieve(",1)
    token="Query:          qdrant.NewQuery(params.Embedding...),"
    if method.count(token)!=1:
        raise ValueError("unreviewed vector method")
    method=method.replace(token,token+"\n\t\tParams:         stlDenseParams(params),")
    path=dest/"retriever.go"
    with path.open("x") as f:
        f.write(start+"func (q *qdrantRepository) VectorRetrieve("+method+
                "func (q *qdrantRepository) KeywordsRetrieve("+end)
    files[str(pkg/"repository.go")]=str(path)
    for name in (["dense.go","dense_test.go"] if test else ["dense.go"]):
        if (pkg/name).exists():
            raise FileExistsError(name)
        files[str(pkg/name)]=str(HERE/name)
    if test:
        key=str(pkg/"focus_probe_test.go")
        raw=Path(files[key]).read_bytes()
        if sha256(raw).hexdigest()!="55bc6939892680ab6dd08fb97fd1548ab13dce8e391764c5ff0d58ebf90fbf84":
            raise ValueError("changed driver")
        code=raw.decode()
        prefix,_=code.split("\t\tif len(r.Targets) > 0 {",1)
        prefix=prefix.replace("Allowed, Targets []string","Allowed, Targets []string\n Vector []float32\n Rotation int")
        with (dest/"probe_test.go").open("x") as f:
            f.write(prefix+'''check(len(r.Targets)==0 && r.Query=="vector-control")
denseControl(ctx,repo,name,p,allowed,r.Vector,r.Rotation,check,result)
cancel()
emit(result)
}
}
''')
        files[key]=str(dest/"probe_test.go")
    with (dest/"dense.json").open("x") as f:
        json.dump(overlay,f)


if __name__=="__main__":
    prepare(Path(sys.argv[1]),Path(sys.argv[2]),test="--test" in sys.argv[3:])

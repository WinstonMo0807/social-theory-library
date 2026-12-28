"""Private read-only four-arm integration test with unmodified native fusion."""
from pathlib import Path
from hashlib import sha256
import sys
import json

from dense_overlay import prepare, HERE


def matrix(repo,dest):
    repo,dest=repo.resolve(),dest.resolve()
    prepare(repo,dest)
    overlay=json.loads((dest/"dense.json").read_bytes())
    pkg=repo/"internal/application/repository/retriever/qdrant"
    def attach(name,content):
        if (pkg/name).exists():
            raise FileExistsError(name)
        with (dest/name).open("x") as f:
            f.write(content)
        overlay["Replace"][str(pkg/name)]=str(dest/name)
    original=(HERE/"shelf_test.go").read_bytes()
    fusion=(repo/"internal/application/service/knowledgebase_search_fusion.go").read_bytes()
    if (sha256(original).hexdigest()!="ceaab7b564a3a6c459252f64de5f2b2b3fc924fdff56ddf33a27b5764dc9b1b2"
        or sha256(fusion).hexdigest()!="db885f11b07f8c6890cd787130f9aee8de9b9c5f2ca78dc483b572604e18b664"):
        raise ValueError("unreviewed private harness or fusion")
    attach("native_fusion_test.go",fusion.decode().replace("package service","package qdrant",1))
    code=original.decode().replace('"math"','').replace("TestSTLPrivateShelf","TestSTLFocusProbe")
    code=code.replace('os.Getenv("STL_SHELF") != "local-verified"','os.Getenv("STL_FOCUS") != "read-only"')
    before,rest=code.split("if init.Create {",1)
    rest=rest[rest.index("emit := func"):]
    code=before+'check(!init.Create && exists,"existing only")\n'+rest
    code=code.replace('emit(map[string]bool{"ready": true})','''size,err:=c.Count(ctx,&q.CountPoints{CollectionName:name,Exact:proto.Bool(true)})
check(err==nil,"read count")
emit(size)''')
    before,rest=code.split('case "append":',1)
    code=before+rest[rest.index('case "search":'):]
    code=code.replace('stlKeyword = ""','stlKeyword,stlFocus,stlDense = "","",""')
    code=code.replace('stlKeyword = "on"','stlKeyword,stlFocus = "on","on"')
    code=code.replace('b := run("patched", kw)','run("patched", kw)')
    code=code.replace('v := run("dense",','v := run("native_dense",')
    code=code.replace('for label, rows := range map[string][]*types.IndexWithScore{"native": a, "candidate": b} {',
        '''stlDense="wide"
run("dense",func() ([]*types.RetrieveResult,error){return repo.VectorRetrieve(ctx,params)})
for label,rows:=range map[string][]*types.IndexWithScore{"native":a} {''')
    if any(t in code for t in ("Upsert","ensureCollection","case \"append\"",'"candidate"')):
        raise RuntimeError("unexpected branch")
    attach("private_compare_test.go",code)
    with (dest/"matrix.json").open("x") as f:
        json.dump(overlay,f)


if __name__=="__main__":
    matrix(Path(sys.argv[1]),Path(sys.argv[2]))

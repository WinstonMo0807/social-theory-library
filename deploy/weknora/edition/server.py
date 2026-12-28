"""Assemble the isolated Standard binary. The local receipt contains only identities and digests."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys

HERE=Path(__file__).resolve().parent
SEAL="348e17ad98d23bad2e72df0b2d4bee4e40d78de67dc726eb9efea04382c59d72"
ROUTES="b419b1dfe11e8f934f1763c84bceac049af0536bbd43032ff62177948dc9529c"


def prepare(repo,dest,seal):
    repo=repo.resolve(strict=True)
    raw=seal.read_bytes()
    if sha256(raw).hexdigest() not in (SEAL,"ac85fb3c713ca45b4defde88b8fd06923c373f6e4d6273ad20d6a8728c6af1ca"):
        raise ValueError("unapproved manifest")
    for sub in ("types","wiki"):
        (dest/sub).mkdir(mode=0o700)
    runpy.run_path(str(HERE/"overlay.py"))["overlay"](repo,dest/"types")
    runpy.run_path(str(HERE.parent/"wiki"/"overlay.py"))["prepare"](repo,dest/"wiki")
    files={}
    for sub in ("types","wiki"):
        files.update(json.loads((dest/sub/"overlay.json").read_bytes())["Replace"])
    def replace(path,text):
        target=dest/path.name
        with target.open("x") as f:
            f.write(text)
        files[str(path)]=str(target)
    def inject(code,pattern,extra):
        if code.count(pattern)!=1:
            raise ValueError("upstream changed")
        return code.replace(pattern,pattern+"\n\t"+extra)
    routes=repo/"internal/router/routes_knowledge.go"
    if sha256(routes.read_bytes()).hexdigest()!=ROUTES:
        raise ValueError("unreviewed route")
    replace(routes,inject(routes.read_text(),
        'kb.POST("/manual", g.OwnedKBOrAdmin(), g.KBAccessWrite("id"), handler.CreateManualKnowledge)',
        'kb.POST("/stl-edition", g.Admin(), g.OwnedKBOrAdmin(), g.KBAccessWrite("id"), handler.ImportSTLEdition)'))
    q=repo/"internal/application/repository/retriever/qdrant/repository.go"
    code=Path(files[str(q)]).read_text()
    code=inject(code,'func (q *qdrantRepository) BatchSave(ctx context.Context,\n\tembeddingList []*types.IndexInfo, additionalParams map[string]any,\n) error {',
                'if op := types.STLIndex(ctx); op != nil {return q.stlAppend(ctx,op,embeddingList,additionalParams)}')
    code=inject(code,'func (q *qdrantRepository) BatchUpdateChunkEnabledStatus(ctx context.Context, chunkStatusMap map[string]bool) error {',
                'if op := types.STLIndex(ctx); op != nil {return q.stlEnable(ctx,op,chunkStatusMap)}')
    replace(q,code)
    with (dest/"seal.go").open("x") as f:
        f.write("package service\nconst stlEditionSeal = "+json.dumps(raw.decode())+"\n")
    for directory,src in (("types","gate"),("application/service","service"),("application/service","seal"),
                          ("application/service","service_test"),("application/service","approvals"),
                          ("application/repository","repository"),("handler","handler"),
                          ("application/repository/retriever/qdrant","points")):
        key=repo/"internal"/directory/("stl_"+src+".go")
        if key.exists() or key.is_symlink() or str(key) in files:
            raise FileExistsError(key)
        files[str(key)]=str((dest if src=="seal" else HERE)/(src+".go"))
    with (dest/"overlay.json").open("x") as f:
        json.dump(dict(Replace=files),f)
    with (dest/"inputs.json").open("x") as f:
        json.dump({str(Path(k).relative_to(repo)):sha256(Path(v).read_bytes()).hexdigest()
                   for k,v in files.items()},f,sort_keys=True)


if __name__=="__main__":
    prepare(*(Path(x) for x in sys.argv[1:]))

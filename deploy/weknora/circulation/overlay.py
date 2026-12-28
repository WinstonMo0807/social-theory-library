"""Build only the isolated search projection. No new handler, permission, or import API."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
from uuid import UUID, uuid5

HERE = Path(__file__).resolve().parent
PINS = {"public-packets.json":"348e17ad98d23bad2e72df0b2d4bee4e40d78de67dc726eb9efea04382c59d72",
        "shelf-requests.json":"ac85fb3c713ca45b4defde88b8fd06923c373f6e4d6273ad20d6a8728c6af1ca"}
SEARCH = "7b970096092bfe9ba3cf757801f99a23cf65ca014ec921f4fd6611fe041b81f4"
RERANK = "661def61298dd17570c369732064daeaa4a534ff34ba87715703230c2e6e4894"


def verify(file, pin):
    raw = file.read_bytes()
    if file.is_symlink() or sha256(raw).hexdigest() != pin:
        raise ValueError("unreviewed source")
    return raw


def prepare(repo, folder, shelf):
    if folder.is_symlink() or folder.stat().st_mode & 0o077 or folder.is_relative_to(repo):
        raise ValueError("private build folder required")
    repo, folder = repo.resolve(), folder.resolve()
    def git(*args):
        return subprocess.check_output(["git","-C",str(repo),*args], text=True).strip()
    if git("rev-parse","HEAD") != "71c32af9273482e0dad013d0e3bea2f4d719516c" or git("status","--porcelain"):
        raise ValueError("upstream drift")
    pilot, group = [json.loads(verify(shelf/name,pin)) for name,pin in PINS.items()]
    documents = {}
    for row in [pilot,*group["documents"]]:
        kb = row["binding"]["kb"]
        documents[str(uuid5(UUID(kb), row["document"]))] = kb
    if len(documents) != 58 or len(set(documents.values())) != 3:
        raise ValueError("inventory")
    prior = folder/"wiki"
    prior.mkdir(mode=0o700)
    runpy.run_path(str(HERE.parent/"wiki"/"overlay.py"))["prepare"](repo,prior)
    files = json.loads((prior/"overlay.json").read_bytes())["Replace"]
    package = repo/"internal/application/service"
    def write(name, content):
        dest = folder/name
        with dest.open("x") as out:
            out.write(content)
        files[str(package/name)] = str(dest)
    for name in ("stl_manifest.go","stl_filter.go","stl_filter_test.go"):
        if (package/name).exists() or (package/name).is_symlink() or str(package/name) in files:
            raise FileExistsError(name)
    write("stl_manifest.go", "package service\nvar stlHead = "+json.dumps(str(folder/"active.json"))+
          "\nconst stlShelf = "+json.dumps(group["scope"])+"\nvar stlDocuments = map[string]string"+
          json.dumps(documents,sort_keys=True)+"\n")
    for name in ("filter.go","filter_test.go"):
        files[str(package/("stl_"+name))] = str(HERE/name)
    for name, pin, method, replacement in (
        ("knowledgebase_search.go", SEARCH, "HybridSearch", "stlHybrid"),
        ("knowledgebase_search_rerank.go", RERANK, "HybridSearchWithRerank", "stlRanked"),
    ):
        text = verify(package/name,pin).decode()
        def replace(old, new):
            nonlocal text
            if text.count(old) != 1:
                raise ValueError("upstream method changed")
            text = text.replace(old,new)
        replace("func (s *knowledgeBaseService) "+method+"(", "func (s *knowledgeBaseService) "+replacement+"(")
        if pin == RERANK:
            replace("params types.SearchParams,\n) (*types.RetrievalResult, error)",
                    "params types.SearchParams, gate *stlSelection,\n) (*types.RetrievalResult, error)")
            replace("diag.CandidateCount = len(candidates)",
                    "if err := gate.verify(candidates); err != nil { return nil, err }\n\tdiag.CandidateCount = len(candidates)")
        write(name,text)
    for name, data in [("overlay.json",dict(Replace=files)),
                       ("inputs.json",{str(Path(k).relative_to(repo)):sha256(Path(v).read_bytes()).hexdigest()
                                       for k,v in files.items()})]:
        with (folder/name).open("x") as out:
            json.dump(data,out,sort_keys=True)


if __name__ == "__main__":
    prepare(*map(Path,sys.argv[1:]))

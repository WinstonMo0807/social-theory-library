"""History must refer to the same private worksheet, not merely two equal titles."""
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def paths(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for sub in ("evals/weknora","apps/stl-operations-macos"):
        monkeypatch.syspath_prepend(str(root/sub))


def case():
    from catalog.services.knowledge_sources import digest

    class Journal:
        def __init__(self):
            self.receipts = {}

        def read(self,version,kind):
            return self.receipts.get((version,kind))

    spec = dict(status="draft",title="双读𠀀",slug="test")
    pages = []
    journal = Journal()
    head = digest(["continuous-wiki-1","kb",spec])
    for n in (1,2):
        content = "[原页](https://books.winstonmo.com/reader/local)"*n
        dep = [n]
        draft = dict(content=content,dependencies=dep,publication_eligible=False,retrieval_eligible=False,
                     status="draft",revision=digest([content,dep]))
        pages.append(dict(draft=draft,spec=spec))
        head = digest([head,n,digest(content),digest(dep)])
        for kind in ("verified","intent"):
            journal.receipts[n,kind] = dict(version=n,proof=digest(dep),projection=head,
                                            page=None if n==1 and kind=="intent" else "p")
    return pages,journal,digest


def test_headers_and_links_masked_except_ui_fields():
    from books.worksheet_vue import parameters
    pages,journal,digest = case()
    job = parameters("kb",pages,journal,digest)
    assert len(job["versions"])==2
    assert job["links"]==[digest("https://books.winstonmo.com/reader/local")]*2
    assert job["firstLength"]==len(job["title"]+"\n\n"+pages[0]["draft"]["content"])+1


@pytest.mark.parametrize("bad", ["kb","history","page","private","extra","link","dependency","head"])
def test_refuse_drift(bad):
    from books.worksheet_vue import parameters
    pages,journal,digest = case()
    if bad=="history":
        journal.receipts.pop((1,"intent"))
    if bad=="page":
        journal.receipts[2,"verified"]["page"]="other"
    if bad=="private":
        pages[0]["draft"]["publication_eligible"]=True
    if bad=="extra":
        journal.receipts[3,"intent"]=dict(version=3)
    if bad=="link":
        pages[1]["draft"]["content"]+="[else](https://invalid.example/)"
    if bad=="dependency":
        pages[0]["draft"]["dependencies"].append(3)
    if bad=="head":
        journal.receipts[1,"verified"]["projection"]="incorrect"
    with pytest.raises((RuntimeError,ValueError,AssertionError)):
        parameters("other" if bad=="kb" else "kb",pages,journal,digest)

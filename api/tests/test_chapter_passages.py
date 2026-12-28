from copy import deepcopy

import pytest

from catalog.services.academic_reading import digest
from catalog.services.retrieval import chapter_passages as cp, chapter_threads as ct
from .test_chapter_threads import setup_chapter, guard


def sample():
    args = setup_chapter()
    book, atlas, lexicon = args[0],args[2],args[-2]
    t = ct.assemble(*args)
    def row(key,n,a,b):
        return [key,n,a,b,key+"-anchor",digest(book.pages[n-1].text[a:b]),"input"]
    def pos(key,i):
        s, = t.proofs[t.rows[i]["original"]]["segments"]
        return row(key,s["page_number"],s["start"],s["end"])
    records = [row("first",1,5,len(book.pages[0].text)),row("next",2,0,6),
               pos("source",2),pos("literal",4),pos("other",5),row("chapter",3,0,4),
               row("outside",4,0,len(book.pages[3].text))]
    windows = cp.intervals(book,t,atlas,records)
    vectors = {k:[1.0,float(k=="literal")]+[0.0]*382 for k in windows}
    return book,t,atlas,lexicon,windows,vectors


def test_context_does_not_replace_a_literal_link_or_imply_relevance():
    book,t,atlas,lex,windows,v=sample()
    assert set(windows)=={"first","next","source","other","literal"}
    report = cp.propose(book,t,windows,v,"local",lex,guard)
    graph,proofs = cp.replay(book,t,atlas,report,lex,guard)
    assert report["counts"]["scorable"]==report["counts"]["control"]==len(t.links())==3
    assert report["counts"]["dense1"]==0 and report["counts"]["dense3"]==3
    assert report["counts"]["lexical1"]==3
    assert graph.collection(kind="chapter_revisit")==t.links()
    paths=graph.collection(kind="passage_revisit")
    assert len(paths)==3
    assert len({p["proposal"] for p in paths})==3
    for p in paths:
        assert p["lines"]==[5] and p["rank"]==1 and p["similarity"]==1
        assert "受访者" in "".join(book.verify(proofs[p["target"]]))
        assert p["meaning"]=="unverified" and not p["speaker_verified"]
        assert not p["publication_eligible"] and not p["retrieval_eligible"]
        assert p in graph.backlinks(p["basis"])
        assert p["id"] in graph.affected([t.rows[5]["original"]])
        if not p["proposal"]:
            assert len(p["source_windows"])==2
    assert report==cp.propose(book,t,dict(reversed(list(windows.items()))),v,"local",lex,guard)


def test_same_location_multiple_interpretations_and_removal():
    b,t,a,lex,w,v=sample()
    report=cp.propose(b,t,w,v,"m",lex,guard)
    def paths(*withdrawn):
        graph,_=cp.replay(b,t,a,report,lex,guard,withdrawn=withdrawn)
        return graph.collection(kind="passage_revisit")
    links=paths()
    note=next(v["proposal"] for v in links if v["proposal"])
    assert paths(note)==[p for p in links if p["proposal"]!=note]
    assert not paths("other-anchor") and not paths("other") and not paths(b.pages[2].key)
    assert len(paths("first"))==2 and paths()==links
    for key in [b.source["rev"],b.source["asset"],t.group["id"],b.snapshot]:
        with pytest.raises(ValueError):
            paths(key)
    for field in ("snapshot","thread","version","lexicon"):
        with pytest.raises(ValueError):
            cp.replay(b,t,a,{**report,field:"wrong"},lex,guard)
    for i,x in [(3,[]),(4,"source"),(5,0),(6,1.1)]:
        broken=deepcopy(report)
        broken["leads"][0][i]=x
        with pytest.raises(ValueError):
            cp.replay(b,t,a,broken,lex,guard)


def test_missing_and_malformed_vectors_do_not_become_silent_failures():
    b,t,a,lex,w,v=sample()
    def run(w,v):
        return cp.propose(b,t,w,v,"m",lex,guard)
    for changed in [[], [True]*384,[0]*384,[float("inf")]*384,[float("nan")]*384]:
        with pytest.raises(ValueError):
            run(w,dict(v,source=changed))
    with pytest.raises(ValueError):
        run(w,{})
    item=w["literal"]["window"]
    with pytest.raises(ValueError):
        cp.intervals(b,t,a,[item,item])
    with pytest.raises(ValueError):
        cp.intervals(b,t,a,[item[:5]+["stale",item[-1]]])
    empty=run({},{})
    assert empty["counts"]["unscorable"]==empty["counts"]["control"]==3
    assert empty["counts"]["no_source_window"]==3 and not empty["leads"]
    assert not run({"source":w["source"]},{"source":v["source"]})["leads"]
    without=run({k:x for k,x in w.items() if k!="literal"},{k:x for k,x in v.items() if k!="literal"})
    assert without["counts"]["control_missing_target"]==3 and len(without["leads"])==3

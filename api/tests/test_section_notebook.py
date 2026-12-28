from copy import deepcopy
import pytest

from catalog.services.retrieval import section_notebook as sn
from .test_ordered_compilation import setup,bind,oc,guard
from .test_argument_ranges import inputs
from .test_ordered_review import reading


def section():
    book,rows,packet,one=setup()
    two=dict(one,问题="另一个问题",释义="仍需核实。",限定=[],举例=[])
    record=bind(book,rows,packet,one,two)
    first,second=record["entries"]
    r=sn.review.bind(book,record,first,"m",reading(book,record,first,分句={"1":"B","2":"G","3":"F","4":"D"}))
    view=oc.project(book,[record])
    args=(*inputs(book)[:4],0,[record],view,{r["unit"]:r},guard)
    return book,args,first["unit"]["id"],second["unit"]["id"],r


def test_incomplete_source_never_appears_as_finished_section():
    b,args,u,v,r=section()
    missing=list(args)
    missing[5]=[]
    with pytest.raises(ValueError,match="reading_gap"):
        sn.build(*missing)
    for k in [b.source["edition"],b.source["revision"],b.pages[1].key,args[5][0]["id"]]:
        assert sn.build(*args,withdrawn=[k]) is None
    page=sn.build(*args)
    data,refs=page
    assert data["counts"]["changed"]==1 and data["counts"]["extra_cautions"]==1
    assert data["counts"]["shared"]==1 and len(data["sentences"])==3
    assert all(b.verify(x) for x in refs.values())
    assert not data["publication_eligible"] and not data["retrieval_eligible"]
    assert sn.build(*args,withdrawn=[u])[0]["blocks"].keys()=={v}
    restored=sn.build(*args,withdrawn=[r["id"]])[0]
    assert restored["blocks"][u]["second"] is None and restored["blocks"][v]==data["blocks"][v]
    assert sn.build(*args)==page


def test_only_selected_notes_receive_backlinks_and_original_page_targets():
    b,args,u,v,r=section()
    view=args[6]
    page=sn.build(*args)
    main=sn.markdown(b,page,view,[u])
    assert view.notes[v] not in main and "另一个问题" not in main
    assert "复读另提反对" in main and "?page=2&revision=" in main and "支持 → 背景" in main
    whole=sn.markdown(b,page,view,[v,u])
    assert whole==sn.markdown(b,page,view,[u,v])
    assert whole.count("共用摘录，分别核对")==2 and f"[[#^{view.notes[u]}]]" in whole
    corrupt=deepcopy(page)
    corrupt[0]["blocks"][v]["selected"]=[]
    with pytest.raises(ValueError):
        sn.markdown(b,corrupt,view,[u,v])
    with pytest.raises(ValueError):
        sn.markdown(b,sn.build(*args,withdrawn=[v]),view,[v])

from pathlib import Path
import pytest

from catalog.services.research import scan_excerpts as sx
from .test_academic_reading import volume


def example():
    book = volume("甲乙丙丁","戊己")
    ref = book.evidence([(1,0,4),(2,0,2)])
    case = dict(ref=ref,uses=[["a","supports","x",[]],["b","supports","x",[]]])
    info = dict(ref=ref["id"],snapshot=book.snapshot,visual_confirmation=False,semantic_acceptance=None)
    rows = [dict(info,part=0,page_id=book.pages[0].key,page=1,state="block_hint",source="ocr",
                 blocks=[dict(id=x) for x in ("p","q")],character_positions=False),
            dict(info,part=1,page_id=book.pages[1].key,page=2,state="exact",boxes=[[0,0,1,1]],start=1,end=3)]
    image = dict(page=book.pages[0].key,content=book.pages[0].checksum,snapshot=book.snapshot,approved=False,
                 visual_review=None, states={"p":"same","q":"different","else":"not_aligned"})
    return book,case,rows,{image["page"]:image},{"x":[ref["id"],[[0,"scan",["q"]],[1,"layer",[1,3]]]]}


def test_quote_only_counts_intersecting_blocks_once_and_preserves_layer():
    args = example()
    data = sx.bind(*args)
    assert data["selected"]=={"different":1} and data["counts"]=={"same":1,"different":1}
    text = sx.describe(data,*args[:2])
    assert "文字层" in text and "去重" in text and "须看原图" in text
    args[1]["uses"]=[]
    with pytest.raises(ValueError):
        sx.describe(data,*args[:2])
    assert "未直接选用" in sx.describe(sx.bind(*args),*args[:2])


@pytest.mark.parametrize("cause",["page","part","off_row","foreign","unknown","approval","label","parent","position"])
def test_wrong_page_never_appears_as_a_checked_quotation(cause):
    book,case,rows,images,selected=example()
    image = next(iter(images.values()))
    if cause=="page":
        rows[0]["page_id"]=book.pages[1].key
    elif cause=="part":
        rows.reverse()
    elif cause=="off_row":
        selected["x"][1][0][2]=["else"]
    elif cause=="foreign":
        image["content"]="moved"
    elif cause=="unknown":
        image["states"]["q"]="verified"
    elif cause=="approval":
        image["approved"]=True
    elif cause=="label":
        selected["x"][1][0][1]="layer"
    elif cause=="parent":
        selected["x"][0]="other"
    elif cause=="position":
        selected["x"][1][0][0]=True
    with pytest.raises(ValueError):
        sx.bind(book,case,rows,images,selected)


def test_old_report_never_carries_across_branches(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]/"apps/stl-operations-macos"))
    import scan_followup as app
    row=dict(checkpoint="x",source="s",state="image_comparison")
    layout=dict(checkpoint="l",knowledge="k",source="s",state="private_layout_trial")
    report=dict(knowledge="k",source="s",layout="l",version=sx.VERSION,index=app.scan_queue.INDEX,
                published=False,approved=False,cases={"c":{}})
    def load(tag):
        assert tag=="x"
        return report
    assert app.results(row,layout,"s","k",load)==report["cases"]
    assert app.results(row,layout,"s2","k",load) is None
    assert app.results(row,layout,"s","k2",load) is None
    assert app.results(row,dict(layout,checkpoint="l2"),"s","k",load) is None
    assert app.results({},layout,"s","k",load) is None
    with pytest.raises(ValueError):
        app.results(row,layout,"s","k",lambda _: dict(report,published=True))

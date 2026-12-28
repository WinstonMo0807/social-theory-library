import pytest

from catalog.services.research import unindexed_pages as audit
from catalog.services.retrieval.word_survey import locate
from .test_academic_reading import volume,guard


def test_empty_runs_never_bridge_evidence():
    book=volume("","\n","理论","\u3000","","脉络","\t")
    expected=[(1,None,3,2),(2,None,3,2),(4,3,6,2),(5,3,6,2),(7,6,None,1)]
    assert [(r["number"],r["left"],r["right"],r["run"]) for r in audit.gaps(book)]==expected
    for mode in ("exact","ignore_space"):
        assert not list(locate(book,["理论脉络"],mode,guard))
    assert not list(audit.gaps(volume("一")))
    assert all(not r["left"] and not r["right"] for r in audit.gaps(volume("","")))


@pytest.mark.parametrize("layer,pixels,expected",[
    ("",b"\xff\xff","white_sample"),("",b"\xfe\xfe","flat_tone"),
    ("\n",b"\xff\xfc","variable"),("\ufffd",b"\x00\xff","variable"),
    ("三",b"\xff\xff","pdf_text"),("123",b"\x00\xff","pdf_text")])
def test_pixel_samples_are_not_inferred_text(layer,pixels,expected):
    result=audit.measure(layer,memoryview(pixels),2,1)
    assert result["kind"]==expected
    assert result["letters"]==int(layer=="三") and result["digits"]==3*int(layer=="123")
    assert "text" not in result and "pixels" not in result


@pytest.mark.parametrize("w,h,b",[(0,0,b""),(1,1,b"xx"),(1,True,b"x"),(1053,1,b"x"*1053)])
def test_wrong_raster_is_rejected(w,h,b):
    with pytest.raises(ValueError):
        audit.measure("",b,w,h)


def test_physical_pdf_layer_is_a_review_lead_only():
    import fitz
    book=volume("","")
    one,two=audit.gaps(book)
    with fitz.open() as pdf:
        pdf.new_page()
        pdf.new_page().insert_text((45,45),"Theory 123")
        first=audit.inspect(book,one,pdf[0],guard)
        second=audit.inspect(book,two,pdf[1],guard)
        assert first["kind"]=="white_sample" and second["kind"]=="pdf_text"
        assert second["letters"]==6 and second["digits"]==3
        assert all(not p["eligible_as_text"] and not p["human_checked"] for p in (first,second))
        assert "Theory" not in str(second)
        with pytest.raises(ValueError,match="wrong_revision_page"):
            audit.inspect(book,dict(two,id="changed"),pdf[1],guard)
        with pytest.raises(ValueError,match="different_physical_page"):
            audit.inspect(book,two,pdf[0],guard)
        def pause():
            raise InterruptedError()
        with pytest.raises(InterruptedError):
            audit.inspect(book,two,pdf[1],pause)

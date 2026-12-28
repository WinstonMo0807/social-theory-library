"""Independent triage for physical pages with no searchable text in one authorized revision.

No OCR or inferred text. A rendering is a measurement, never a certificate of a blank page.
"""
from hashlib import sha256

from ..academic_reading import digest, ensure


def gaps(book):
    """Group consecutive empty pages, keeping the adjacent real page numbers (if any)."""
    n=len(book.pages)
    i=0
    while i<n:
        if book.pages[i].text.strip():
            i+=1
            continue
        start=i
        while i<n and not book.pages[i].text.strip():
            i+=1
        for page in book.pages[start:i]:
            ensure(digest(page.text)==page.checksum and page.key and
                   book.pages[page.number-1]==page,"different_page")
            yield dict(id=page.key,number=page.number,checksum=page.checksum,
                       left=start or None,right=i+1 if i<n else None,run=i-start)


def measure(layer,pixels,width,height):
    """Store no raw image, OCR result, or inferred source quote."""
    ensure(type(layer) is str and type(width) is type(height) is int and
           0<width<=1052 and 0<height<=1052 and len(pixels)==width*height
           and isinstance(pixels,(bytes,memoryview)) and
           (isinstance(pixels,bytes) or pixels.format=="B"),"invalid_sample")
    marks=sum(c.isprintable() and not c.isspace() and c!="\ufffd" for c in layer)
    letters=sum(c.isalpha() for c in layer)
    digits=sum(c.isdecimal() for c in layer)
    low,high=min(pixels),max(pixels)
    kind=("pdf_text" if marks else "variable" if low!=high else
          "white_sample" if low==255 else "flat_tone")
    return dict(kind=kind,layer_marks=marks,letters=letters,digits=digits,
                replacement=layer.count("\ufffd"),minimum=low,maximum=high,
                width=width,height=height,render=sha256(pixels).hexdigest())


def inspect(book,expected,page,check):
    import fitz
    check()
    index=page.number
    ensure(type(index) is int and 0<=index<len(book.pages)
           and index+1==expected["number"],"different_physical_page")
    source=book.pages[index]
    ensure(source.key==expected["id"] and source.checksum==expected["checksum"]
           and not source.text.strip() and source.number==index+1,"wrong_revision_page")
    w,h=page.rect.width,page.rect.height
    ensure(0<w<=14400 and 0<h<=14400,"unsupported_box")
    scale=min(1.5,1050/max(w,h))
    layer=page.get_text("text")
    check()
    px=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csGRAY,alpha=False,annots=False)
    check()
    ensure(px.n==1 and px.stride==px.width,"wrong_frame")
    result=measure(layer,px.samples_mv,px.width,px.height)
    check()
    return dict(expected,**result,rotation=page.rotation,annotations=page.first_annot is not None,
                widgets=page.first_widget is not None,cropped=page.cropbox!=page.mediabox,
                human_checked=False,eligible_as_text=False)

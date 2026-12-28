"""Locate a revision span in a PDF text layer. No file fetching, cache writes or OCR."""
from dataclasses import dataclass

from ..academic_reading import digest,ensure
from ..document_structure import align_text
from ..page_geometry import native_geometry,normalized_bbox,validated_geometry

VERSION = "physical-quotation-1"


@dataclass(frozen=True)
class Layer:
    page: int
    text: str
    glyphs: tuple
    geometry: dict

    @classmethod
    def from_page(cls,page):
        import fitz
        page_space = validated_geometry(native_geometry(page),source_page=page)
        ensure(page_space,"page_geometry")
        raw = page.get_text("rawdict",sort=True,flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
        # Follow the native importer's line and block breaks. Never silently correct characters.
        out = []
        for bi,block in enumerate(raw["blocks"]):
            if block.get("type")!=0:
                continue
            lines = []
            for li,line in enumerate(block["lines"]):
                chars = [(c,((bi,li),g["bbox"])) for span in line["spans"] for g in span["chars"]
                         for c in g["c"]]
                text = "".join(ch for ch,_ in chars)
                if text.strip():
                    if lines:
                        lines.append(("\n",None))
                    lines.extend(chars[len(text)-len(text.lstrip()):len(text.rstrip())])
            if lines:
                if out:
                    out.extend([("\n",None)]*2)
                out.extend(lines)
        return cls(page.number+1,"".join(v for v,_ in out),tuple(v for _,v in out),page_space)

    def rectangles(self,a,b):
        rows = {}
        for ch,glyph in zip(self.text[a:b],self.glyphs[a:b],strict=True):
            if ch.isspace():
                continue
            if glyph is None:
                return []
            line,r = glyph
            if not normalized_bbox(r,self.geometry):
                return []
            x0,y0,x1,y1 = rows.get(line,r)
            rows[line] = [min(x0,r[0]),min(y0,r[1]),max(x1,r[2]),max(y1,r[3])]
        boxes = [normalized_bbox(r,self.geometry) for r in rows.values()]
        return boxes if all(boxes) else []


def locate(book,ref,index,layer):
    """The caller verifies the asset hash. A hit on one side never verifies the other page."""
    text = book.verify(ref)
    ensure(type(index) is int and 0<=index<len(text),"bad_segment")
    seg = ref["segments"][index]
    page = seg["page_number"]
    ensure(layer.page==page and len(layer.text)==len(layer.glyphs),"wrong_page")
    page_equal = book.pages[page-1].text==layer.text
    result = dict(version=VERSION,ref=ref["id"],part=index,page=page,page_id=seg["page_id"],
                  snapshot=book.snapshot,asset=ref["asset"],revision=ref["rev"],
                  layer=digest(layer.text),same_page_text=page_equal,geometry=digest(layer.geometry),
                  boxes=[],visual_confirmation=False,semantic_acceptance=None)
    word = text[index]
    if not word.strip() or not layer.text.strip():
        return dict(result,state="blank" if not word.strip() else "no_text_layer")
    if page_equal:
        a,b = seg["start"],seg["end"]
        ensure(layer.text[a:b]==word,"bad_offset")
    else:
        aligned = align_text(layer.text,word)
        if not aligned:
            body,needle = "".join(layer.text.split()),"".join(word.split())
            first = body.find(needle)
            state = "ambiguous" if first>=0 and body.find(needle,first+1)>=0 else "unresolved"
            return dict(result,state=state)
        a,b = aligned
    actual = layer.text[a:b]
    if word!=actual:
        # An alignment is a lead, not a glyph-for-character proof of a corrected quotation.
        state = "layout_only" if "".join(word.split())=="".join(actual.split()) else "typography_only"
        return dict(result,state=state)
    boxes = layer.rectangles(a,b)
    return dict(result,state="exact" if boxes else "no_geometry",boxes=boxes,start=a,end=b)
